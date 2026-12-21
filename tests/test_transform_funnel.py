"""Unit tests for _transform_funnel_result() and _extract_funnel_steps_from_series()."""

from __future__ import annotations

from typing import Any

import pytest

from mixpanel_headless._internal.services.live_query import (
    _extract_funnel_segments_from_series,
    _extract_funnel_steps_from_series,
    _transform_funnel_result,
)
from mixpanel_headless.exceptions import QueryError
from mixpanel_headless.types import FunnelQueryResult

# =============================================================================
# Shared fixtures
# =============================================================================

_SAMPLE_STEPS: list[dict[str, Any]] = [
    {
        "event": "Signup",
        "count": 1000,
        "step_conv_ratio": 1.0,
        "overall_conv_ratio": 1.0,
        "avg_time": 0.0,
        "avg_time_from_start": 0.0,
    },
    {
        "event": "Purchase",
        "count": 120,
        "step_conv_ratio": 0.12,
        "overall_conv_ratio": 0.12,
        "avg_time": 86400.0,
        "avg_time_from_start": 86400.0,
    },
]

_MOCK_RESPONSE: dict[str, Any] = {
    "computed_at": "2025-01-15T12:00:00",
    "date_range": {"from_date": "2025-01-01", "to_date": "2025-01-31"},
    "headers": ["$funnel"],
    "series": {
        "steps": _SAMPLE_STEPS,
    },
    "meta": {"sampling_factor": 1.0},
}

_BOOKMARK_PARAMS: dict[str, Any] = {"sections": {}, "displayOptions": {}}


def _metrics(viewed: int, purchased: int) -> dict[str, Any]:
    """Build one segment's metrics in the insights funnel response shape.

    Mirrors a live ``query_funnel(..., group_by=...)`` response: each metric
    maps the numbered step name to ``{"all": value}``.

    Args:
        viewed: Count at step 1.
        purchased: Count at step 2.

    Returns:
        A metrics dict for a two-step funnel.
    """
    rate = purchased / viewed
    return {
        "count": {"1. Viewed": {"all": viewed}, "2. Purchased": {"all": purchased}},
        "step_conv_ratio": {"1. Viewed": {"all": 1.0}, "2. Purchased": {"all": rate}},
        "overall_conv_ratio": {
            "1. Viewed": {"all": 1.0},
            "2. Purchased": {"all": rate},
        },
        "avg_time": {"1. Viewed": {"all": None}, "2. Purchased": {"all": 600}},
        "avg_time_from_start": {
            "1. Viewed": {"all": None},
            "2. Purchased": {"all": 600},
        },
    }


# One breakdown property (group_by="$os"), as the insights API returns it.
_ONE_LEVEL_SERIES: dict[str, Any] = {
    "Viewed through Purchased": {
        "$overall": _metrics(1000, 100),
        "Android": _metrics(600, 50),
        "iOS": _metrics(400, 50),
    }
}

# Two breakdown properties (group_by=["$os", "Payment Method"]): each first-
# level segment holds its own "$overall" subtotal and second-level segments.
_TWO_LEVEL_SERIES: dict[str, Any] = {
    "Viewed through Purchased": {
        "$overall": _metrics(1000, 100),
        "Android": {
            "$overall": _metrics(600, 50),
            "PayPal": _metrics(200, 20),
            "Credit card": _metrics(400, 30),
        },
        "iOS": {
            "$overall": _metrics(400, 50),
            "PayPal": _metrics(100, 10),
        },
    }
}


# =============================================================================
# TestExtractFunnelStepsFromSeries (T020b)
# =============================================================================


class TestExtractFunnelStepsFromSeries:
    """Tests for _extract_funnel_steps_from_series helper."""

    def test_direct_list_input(self) -> None:
        """Direct list input is returned unchanged."""
        steps = [{"event": "Signup", "count": 100}]

        result = _extract_funnel_steps_from_series(steps)

        assert result is steps

    def test_dict_with_steps_key(self) -> None:
        """Dict containing 'steps' key returns the steps list."""
        series = {"steps": _SAMPLE_STEPS}

        result = _extract_funnel_steps_from_series(series)

        assert result is _SAMPLE_STEPS

    def test_segmented_overall_dict_with_steps(self) -> None:
        """Segmented response with '$overall' dict containing 'steps' returns those steps."""
        inner_steps = [{"event": "Login", "count": 500}]
        series = {"$overall": {"steps": inner_steps}}

        result = _extract_funnel_steps_from_series(series)

        assert result is inner_steps

    def test_segmented_overall_as_list(self) -> None:
        """Segmented response where '$overall' is a list returns that list."""
        overall_list: list[dict[str, Any]] = [{"event": "Signup", "count": 200}]
        series = {"$overall": overall_list}

        result = _extract_funnel_steps_from_series(series)

        assert result is overall_list

    def test_empty_dict_returns_empty_list(self) -> None:
        """Empty dict returns an empty list."""
        result = _extract_funnel_steps_from_series({})

        assert result == []

    def test_non_dict_int_returns_empty_list(self) -> None:
        """Non-dict input (int) returns an empty list."""
        result = _extract_funnel_steps_from_series(42)

        assert result == []

    def test_non_dict_string_returns_empty_list(self) -> None:
        """Non-dict input (string) returns an empty list."""
        result = _extract_funnel_steps_from_series("not a dict")

        assert result == []

    def test_non_dict_none_returns_empty_list(self) -> None:
        """Non-dict input (None) returns an empty list."""
        result = _extract_funnel_steps_from_series(None)

        assert result == []

    def test_steps_key_preferred_over_overall(self) -> None:
        """When both 'steps' and '$overall' keys exist, 'steps' takes precedence."""
        direct_steps = [{"event": "Direct", "count": 1}]
        overall_steps = [{"event": "Overall", "count": 2}]
        series = {
            "steps": direct_steps,
            "$overall": {"steps": overall_steps},
        }

        result = _extract_funnel_steps_from_series(series)

        assert result is direct_steps

    def test_empty_list_input(self) -> None:
        """Empty list input is returned unchanged."""
        result = _extract_funnel_steps_from_series([])

        assert result == []

    def test_dict_with_non_list_steps_falls_through(self) -> None:
        """Dict where 'steps' value is not a list falls through to '$overall' check."""
        series: dict[str, Any] = {
            "steps": "not a list",
            "$overall": [{"event": "Fallback"}],
        }

        result = _extract_funnel_steps_from_series(series)

        assert result == [{"event": "Fallback"}]

    def test_dict_with_unrelated_keys_returns_empty(self) -> None:
        """Dict with keys other than 'steps' and '$overall' returns empty list."""
        series = {"foo": "bar", "baz": [1, 2, 3]}

        with pytest.warns(UserWarning, match="unrecognized format"):
            result = _extract_funnel_steps_from_series(series)

        assert result == []

    # -----------------------------------------------------------------
    # Insights API nested series format (lines 367-437)
    # -----------------------------------------------------------------

    def test_insights_canonical_format(self) -> None:
        """Canonical insights API format extracts step data correctly."""
        series = {
            "Signup through Purchase": {
                "count": {
                    "1. Signup": {"all": 1000},
                    "2. Purchase": {"all": 120},
                },
                "step_conv_ratio": {
                    "1. Signup": {"all": 1.0},
                    "2. Purchase": {"all": 0.12},
                },
                "overall_conv_ratio": {
                    "1. Signup": {"all": 1.0},
                    "2. Purchase": {"all": 0.12},
                },
                "avg_time": {
                    "1. Signup": {"all": 0},
                    "2. Purchase": {"all": 86400},
                },
                "avg_time_from_start": {
                    "1. Signup": {"all": 0},
                    "2. Purchase": {"all": 86400},
                },
            }
        }

        result = _extract_funnel_steps_from_series(series)

        assert len(result) == 2
        assert result[0]["event"] == "Signup"
        assert result[0]["count"] == 1000
        assert result[0]["step_conv_ratio"] == 1.0
        assert result[1]["event"] == "Purchase"
        assert result[1]["count"] == 120
        assert result[1]["overall_conv_ratio"] == 0.12
        assert result[1]["avg_time"] == 86400

    def test_insights_format_numeric_sorting_10_plus_steps(self) -> None:
        """Steps with 10+ entries sort numerically, not lexicographically."""
        count_data = {f"{i}. Step{i}": {"all": 1000 - i * 100} for i in range(1, 12)}
        series = {"Funnel": {"count": count_data}}

        result = _extract_funnel_steps_from_series(series)

        assert len(result) == 11
        # Step 10 should come after step 9, not after step 1
        assert result[0]["event"] == "Step1"
        assert result[8]["event"] == "Step9"
        assert result[9]["event"] == "Step10"
        assert result[10]["event"] == "Step11"

    def test_insights_segmented_format_with_overall(self) -> None:
        """Segmented format extracts $overall metrics."""
        series = {
            "Signup through Purchase": {
                "$overall": {
                    "count": {
                        "1. Signup": {"all": 500},
                        "2. Purchase": {"all": 60},
                    },
                    "step_conv_ratio": {
                        "1. Signup": {"all": 1.0},
                        "2. Purchase": {"all": 0.12},
                    },
                    "overall_conv_ratio": {
                        "1. Signup": {"all": 1.0},
                        "2. Purchase": {"all": 0.12},
                    },
                    "avg_time": {},
                    "avg_time_from_start": {},
                },
                "Chrome": {
                    "count": {"1. Signup": {"all": 300}},
                },
            }
        }

        result = _extract_funnel_steps_from_series(series)

        assert len(result) == 2
        assert result[0]["event"] == "Signup"
        assert result[0]["count"] == 500

    def test_insights_format_missing_metrics_default_to_zero(self) -> None:
        """Missing metric keys default to 0."""
        series = {
            "Funnel": {
                "count": {
                    "1. Signup": {"all": 100},
                    "2. Purchase": {"all": 10},
                },
                # No step_conv_ratio, overall_conv_ratio, avg_time, avg_time_from_start
            }
        }

        result = _extract_funnel_steps_from_series(series)

        assert len(result) == 2
        assert result[0]["step_conv_ratio"] == 0
        assert result[0]["overall_conv_ratio"] == 0
        assert result[0]["avg_time"] == 0
        assert result[0]["avg_time_from_start"] == 0

    def test_insights_format_non_prefixed_step_names(self) -> None:
        """Step names without numeric prefix are used as-is."""
        series = {
            "Funnel": {
                "count": {
                    "Signup": {"all": 100},
                    "Purchase": {"all": 10},
                },
            }
        }

        result = _extract_funnel_steps_from_series(series)

        assert len(result) == 2
        # Without numeric prefix, sorted by fallback key
        events = [s["event"] for s in result]
        assert "Signup" in events
        assert "Purchase" in events

    def test_non_prefixed_step_names_keep_response_order(self) -> None:
        """Custom step labels keep the order the response lists them in."""
        series = {
            "Funnel": {
                "count": {
                    "Signup": {"all": 100},
                    "Checkout": {"all": 40},
                    "Purchase": {"all": 10},
                },
            }
        }

        events = [s["event"] for s in _extract_funnel_steps_from_series(series)]

        assert events == ["Signup", "Checkout", "Purchase"]

    def test_alternative_step_labels_sort_by_their_step_number(self) -> None:
        """A label such as ``"2A or 2B"`` sorts at step 2, keeping its whole label."""
        series = {
            "Funnel": {
                "count": {
                    "1. Viewed": {"all": 100},
                    "10. Paid": {"all": 1},
                    "2A or 2B": {"all": 50},
                    "3. Cart": {"all": 20},
                },
            }
        }

        events = [s["event"] for s in _extract_funnel_steps_from_series(series)]

        assert events == ["Viewed", "2A or 2B", "Cart", "Paid"]

    def test_breakdown_value_named_count_is_not_the_overall_funnel(self) -> None:
        """With no ``$overall``, a breakdown value ``"count"`` isn't read as metrics."""
        series = {
            "Funnel": {
                "count": _metrics(100, 10),
                "other": _metrics(300, 40),
            }
        }

        events = [s["event"] for s in _extract_funnel_steps_from_series(series)]

        # Before, the steps were named after the segment's metrics.
        assert "step_conv_ratio" not in events

    def test_insights_format_scalar_step_data(self) -> None:
        """Scalar metric values (not wrapped in {"all": val}) are returned directly."""
        series = {
            "Funnel": {
                "count": {
                    "1. Signup": 1000,
                    "2. Purchase": 120,
                },
            }
        }

        result = _extract_funnel_steps_from_series(series)

        assert len(result) == 2
        assert result[0]["count"] == 1000
        assert result[1]["count"] == 120

    def test_insights_format_non_dict_count_returns_empty(self) -> None:
        """Non-dict count data is not a metrics dict: warn and return empty."""
        series = {"Funnel": {"count": "not a dict"}}

        with pytest.warns(UserWarning, match="unrecognized format"):
            result = _extract_funnel_steps_from_series(series)

        assert result == []

    def test_insights_trends_format(self) -> None:
        """Trends format with date-keyed sub-dicts extracts from first date."""
        series = {
            "Signup through Purchase": {
                "2025-01-01": {
                    "count": {
                        "1. Signup": {"all": 100},
                        "2. Purchase": {"all": 12},
                    },
                },
                "2025-01-02": {
                    "count": {
                        "1. Signup": {"all": 90},
                    },
                },
            }
        }

        result = _extract_funnel_steps_from_series(series)

        assert len(result) == 2
        assert result[0]["event"] == "Signup"


# =============================================================================
# TestTransformFunnelResult (T020)
# =============================================================================


class TestExtractFunnelSegmentsFromSeries:
    """Per-segment step lists from a group_by funnel response."""

    def test_one_level_breakdown(self) -> None:
        """Each breakdown value becomes a segment; ``$overall`` is not one."""
        segments = _extract_funnel_segments_from_series(_ONE_LEVEL_SERIES)

        assert set(segments) == {"Android", "iOS"}
        android = segments["Android"]
        assert [s["event"] for s in android] == ["Viewed", "Purchased"]
        assert [s["count"] for s in android] == [600, 50]
        assert android[1]["overall_conv_ratio"] == pytest.approx(50 / 600)

    def test_two_level_breakdown_keys_join_the_path(self) -> None:
        """Nested segments are keyed ``"<level 1> / <level 2>"``, leaves only."""
        segments = _extract_funnel_segments_from_series(_TWO_LEVEL_SERIES)

        assert set(segments) == {
            "Android / PayPal",
            "Android / Credit card",
            "iOS / PayPal",
        }
        assert [s["count"] for s in segments["Android / Credit card"]] == [400, 30]

    def test_nested_value_named_count_is_still_walked(self) -> None:
        """A second-level value ``"count"`` doesn't make its parent a leaf."""
        series = {
            "Viewed through Purchased": {
                "$overall": _metrics(1000, 100),
                "iOS": {
                    "$overall": _metrics(400, 50),
                    "count": _metrics(100, 10),
                    "other": _metrics(300, 40),
                },
            }
        }

        segments = _extract_funnel_segments_from_series(series)

        assert set(segments) == {"iOS / count", "iOS / other"}
        assert [s["count"] for s in segments["iOS / count"]] == [100, 10]
        assert [s["count"] for s in segments["iOS / other"]] == [300, 40]

    def test_one_level_value_named_count_is_a_segment(self) -> None:
        """A first-level value ``"count"`` is an ordinary segment."""
        series = {
            "Viewed through Purchased": {
                "$overall": _metrics(1000, 100),
                "count": _metrics(600, 50),
            }
        }

        segments = _extract_funnel_segments_from_series(series)

        assert [s["count"] for s in segments["count"]] == [600, 50]

    def test_nested_values_containing_the_separator_do_not_collide(self) -> None:
        """``("North / West", "Paid")`` and ``("North", "West / Paid")`` stay apart."""
        series = {
            "Viewed through Purchased": {
                "$overall": _metrics(1000, 100),
                "North / West": {
                    "$overall": _metrics(500, 50),
                    "Paid": _metrics(500, 50),
                },
                "North": {
                    "$overall": _metrics(500, 50),
                    "West / Paid": _metrics(250, 25),
                },
            }
        }

        segments = _extract_funnel_segments_from_series(series)

        assert len(segments) == 2
        assert [s["count"] for s in segments["North \\/ West / Paid"]] == [500, 50]
        assert [s["count"] for s in segments["North / West \\/ Paid"]] == [250, 25]

    def test_nested_values_escape_backslashes(self) -> None:
        """A literal backslash is escaped, so ``"a\\/"`` can't fake an escape."""
        series = {
            "Viewed through Purchased": {
                "$overall": _metrics(1000, 100),
                "a\\": {"$overall": _metrics(500, 50), "/ b": _metrics(500, 50)},
                "a": {"$overall": _metrics(500, 50), "\\/ b": _metrics(250, 25)},
            }
        }

        segments = _extract_funnel_segments_from_series(series)

        assert set(segments) == {"a\\\\ / \\/ b", "a / \\\\\\/ b"}

    def test_one_level_values_are_not_escaped(self) -> None:
        """With one breakdown, keys are the raw values, slashes included."""
        series = {
            "Viewed through Purchased": {
                "$overall": _metrics(1000, 100),
                "https://example.com/a": _metrics(600, 50),
            }
        }

        segments = _extract_funnel_segments_from_series(series)

        assert set(segments) == {"https://example.com/a"}

    def test_unsegmented_response_has_no_segments(self) -> None:
        """A funnel without group_by yields no segments."""
        series = {"Viewed through Purchased": _metrics(1000, 100)}

        assert _extract_funnel_segments_from_series(series) == {}

    def test_trends_response_has_no_segments(self) -> None:
        """A trends-mode response (dates, not metrics) yields no segments."""
        series = {
            "Viewed through Purchased": {
                "$overall": {"2023-05-01T00:00:00-07:00": 0.1},
                "Android": {"2023-05-01T00:00:00-07:00": 0.08},
            }
        }

        assert _extract_funnel_segments_from_series(series) == {}

    def test_levels_without_overall_are_walked(self) -> None:
        """``$overall`` is not guaranteed at any level; nodes are told apart by content."""
        series = {
            "Viewed through Purchased": {
                "iOS": {"PayPal": _metrics(100, 10), "$other": _metrics(50, 5)},
                "Android": _metrics(600, 50),
            }
        }

        segments = _extract_funnel_segments_from_series(series)

        assert set(segments) == {"iOS / PayPal", "iOS / $other", "Android"}
        assert [s["count"] for s in segments["iOS / $other"]] == [50, 5]

    def test_nested_value_named_count_without_overall(self) -> None:
        """A level holding a ``"count"`` value is a level even with no subtotal."""
        series = {
            "Viewed through Purchased": {
                "$overall": _metrics(1000, 100),
                "iOS": {"count": _metrics(100, 10), "other": _metrics(300, 40)},
            }
        }

        segments = _extract_funnel_segments_from_series(series)

        assert set(segments) == {"iOS / count", "iOS / other"}

    @pytest.mark.parametrize(
        "key",
        ["$other", "undefined", "$non_numeric_values", "$empty_list", "$else"],
    )
    def test_special_segment_keys_are_segments(self, key: str) -> None:
        """The server's special breakdown buckets are kept as segments."""
        series = {
            "Viewed through Purchased": {
                "$overall": _metrics(1000, 100),
                key: _metrics(10, 1),
            }
        }

        assert [
            s["count"] for s in _extract_funnel_segments_from_series(series)[key]
        ] == [10, 1]

    def test_extra_metric_keys_are_tolerated(self) -> None:
        """``p_value`` and ``property_sum`` / ``property_avg`` don't break a segment."""
        metrics = _metrics(600, 50)
        metrics["p_value"] = {"1. Viewed": {"all": None}, "2. Purchased": {"all": 0.03}}
        metrics["property_sum"] = {"2. Purchased": {"all": 1234.5}}
        series = {
            "Viewed through Purchased": {"$overall": _metrics(1000, 100), "A": metrics}
        }

        segments = _extract_funnel_segments_from_series(series)

        assert [s["count"] for s in segments["A"]] == [600, 50]

    @pytest.mark.parametrize("series", [None, [], "x", 3, {}, {"steps": []}])
    def test_other_shapes_have_no_segments(self, series: Any) -> None:
        """Lists, scalars and legacy shapes yield no segments."""
        assert _extract_funnel_segments_from_series(series) == {}


class TestTransformFunnelResult:
    """Tests for _transform_funnel_result."""

    def test_returns_funnel_query_result(self) -> None:
        """Return type is FunnelQueryResult."""
        result = _transform_funnel_result(_MOCK_RESPONSE, _BOOKMARK_PARAMS)

        assert isinstance(result, FunnelQueryResult)

    def test_computed_at_extracted(self) -> None:
        """computed_at is extracted from the raw response."""
        result = _transform_funnel_result(_MOCK_RESPONSE, _BOOKMARK_PARAMS)

        assert result.computed_at == "2025-01-15T12:00:00"

    def test_from_date_extracted(self) -> None:
        """from_date is extracted from raw['date_range']."""
        result = _transform_funnel_result(_MOCK_RESPONSE, _BOOKMARK_PARAMS)

        assert result.from_date == "2025-01-01"

    def test_to_date_extracted(self) -> None:
        """to_date is extracted from raw['date_range']."""
        result = _transform_funnel_result(_MOCK_RESPONSE, _BOOKMARK_PARAMS)

        assert result.to_date == "2025-01-31"

    def test_steps_data_populated_from_series(self) -> None:
        """steps_data is populated via _extract_funnel_steps_from_series."""
        result = _transform_funnel_result(_MOCK_RESPONSE, _BOOKMARK_PARAMS)

        assert result.steps_data == _SAMPLE_STEPS
        assert len(result.steps_data) == 2
        assert result.steps_data[0]["event"] == "Signup"
        assert result.steps_data[1]["event"] == "Purchase"

    def test_series_preserved_as_raw_data(self) -> None:
        """series field preserves the raw series dict from the response."""
        result = _transform_funnel_result(_MOCK_RESPONSE, _BOOKMARK_PARAMS)

        assert result.series == {"steps": _SAMPLE_STEPS}

    def test_params_preserved_as_bookmark_params(self) -> None:
        """params field preserves the bookmark_params argument."""
        result = _transform_funnel_result(_MOCK_RESPONSE, _BOOKMARK_PARAMS)

        assert result.params == _BOOKMARK_PARAMS

    def test_meta_extracted(self) -> None:
        """meta is extracted from raw['meta']."""
        result = _transform_funnel_result(_MOCK_RESPONSE, _BOOKMARK_PARAMS)

        assert result.meta == {"sampling_factor": 1.0}

    def test_error_response_raises_query_error(self) -> None:
        """Response containing 'error' key raises QueryError."""
        error_response: dict[str, Any] = {"error": "invalid query"}

        with pytest.raises(QueryError, match="invalid query"):
            _transform_funnel_result(error_response, _BOOKMARK_PARAMS)

    def test_error_response_includes_status_code(self) -> None:
        """QueryError from error response has status_code=200 (leaked HTTP 200 error)."""
        error_response: dict[str, Any] = {"error": "bad params"}

        with pytest.raises(QueryError) as exc_info:
            _transform_funnel_result(error_response, _BOOKMARK_PARAMS)

        assert exc_info.value.status_code == 200

    def test_error_response_includes_response_body(self) -> None:
        """QueryError from error response includes the raw response as response_body."""
        error_response: dict[str, Any] = {"error": "timeout"}

        with pytest.raises(QueryError) as exc_info:
            _transform_funnel_result(error_response, _BOOKMARK_PARAMS)

        assert exc_info.value.response_body == error_response

    def test_error_response_includes_request_body(self) -> None:
        """QueryError from error response includes bookmark_params as request_body."""
        error_response: dict[str, Any] = {"error": "bad filter"}
        params = {"sections": {"filters": "invalid"}}

        with pytest.raises(QueryError) as exc_info:
            _transform_funnel_result(error_response, params)

        assert exc_info.value.request_body == params

    def test_missing_date_range_defaults_to_empty_strings(self) -> None:
        """Missing date_range defaults from_date and to_date to empty strings."""
        raw: dict[str, Any] = {
            "computed_at": "2025-01-15T12:00:00",
            "series": {"steps": []},
            "meta": {},
        }

        result = _transform_funnel_result(raw, _BOOKMARK_PARAMS)

        assert result.from_date == ""
        assert result.to_date == ""

    def test_missing_series_raises_query_error(self) -> None:
        """Missing series key raises QueryError."""
        raw: dict[str, Any] = {
            "computed_at": "2025-01-15T12:00:00",
            "date_range": {"from_date": "2025-01-01", "to_date": "2025-01-31"},
            "meta": {},
        }

        with pytest.raises(QueryError, match="missing 'series' key"):
            _transform_funnel_result(raw, _BOOKMARK_PARAMS)

    def test_missing_meta_defaults_to_empty_dict(self) -> None:
        """Missing meta key defaults to empty dict."""
        raw: dict[str, Any] = {
            "computed_at": "2025-01-15T12:00:00",
            "date_range": {"from_date": "2025-01-01", "to_date": "2025-01-31"},
            "series": {"steps": []},
        }

        result = _transform_funnel_result(raw, _BOOKMARK_PARAMS)

        assert result.meta == {}

    def test_missing_computed_at_defaults_to_empty_string(self) -> None:
        """Missing computed_at key defaults to empty string."""
        raw: dict[str, Any] = {
            "date_range": {"from_date": "2025-01-01", "to_date": "2025-01-31"},
            "series": {"steps": []},
            "meta": {},
        }

        result = _transform_funnel_result(raw, _BOOKMARK_PARAMS)

        assert result.computed_at == ""

    def test_minimal_raw_response(self) -> None:
        """Minimal response with series key produces valid result with defaults."""
        raw: dict[str, Any] = {"series": {}}

        result = _transform_funnel_result(raw, {})

        assert isinstance(result, FunnelQueryResult)
        assert result.computed_at == ""
        assert result.from_date == ""
        assert result.to_date == ""
        assert result.steps_data == []
        assert result.series == {}
        assert result.params == {}
        assert result.meta == {}

    def test_empty_response_raises_query_error(self) -> None:
        """Completely empty response raises QueryError due to missing series."""
        with pytest.raises(QueryError, match="missing 'series' key"):
            _transform_funnel_result({}, {})

    def test_segmented_series_extracts_overall_steps(self) -> None:
        """Segmented series with '$overall' dict correctly extracts steps."""
        steps = [{"event": "View", "count": 500}]
        raw: dict[str, Any] = {
            "computed_at": "2025-02-01T00:00:00",
            "date_range": {"from_date": "2025-02-01", "to_date": "2025-02-28"},
            "series": {"$overall": {"steps": steps}},
            "meta": {},
        }

        result = _transform_funnel_result(raw, _BOOKMARK_PARAMS)

        assert result.steps_data == steps

    def test_series_preserved_even_when_segmented(self) -> None:
        """series field preserves the raw segmented dict, not just the extracted steps."""
        segmented_series: dict[str, Any] = {
            "$overall": {"steps": [{"event": "A"}]},
            "segment_1": {"steps": [{"event": "B"}]},
        }
        raw: dict[str, Any] = {
            "computed_at": "2025-03-01T00:00:00",
            "date_range": {"from_date": "2025-03-01", "to_date": "2025-03-31"},
            "series": segmented_series,
            "meta": {},
        }

        result = _transform_funnel_result(raw, _BOOKMARK_PARAMS)

        assert result.series is segmented_series


class TestTransformFunnelResultSegments:
    """``_transform_funnel_result`` keeps the breakdown of a group_by funnel."""

    def test_segments_populated_and_overall_kept(self) -> None:
        """Segments carry the breakdown; ``steps_data`` stays the overall funnel."""
        raw = {**_MOCK_RESPONSE, "series": _ONE_LEVEL_SERIES}

        result = _transform_funnel_result(raw, _BOOKMARK_PARAMS)

        assert set(result.segments) == {"Android", "iOS"}
        assert [s["count"] for s in result.steps_data] == [1000, 100]
        assert result.overall_conversion_rate == pytest.approx(0.1)

    def test_unsegmented_result_has_empty_segments(self) -> None:
        """Without group_by, ``segments`` is empty."""
        result = _transform_funnel_result(_MOCK_RESPONSE, _BOOKMARK_PARAMS)

        assert result.segments == {}
