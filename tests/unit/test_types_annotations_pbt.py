"""Property-based tests for annotation date normalization.

The annotations API accepts only ``%Y-%m-%d %H:%M:%S``. ``CreateAnnotationParams``
normalizes the date forms it accepts into that one form.

Properties tested:
- Every accepted spelling of a datetime normalizes to the same API string
- A normalized date is a fixed point: normalizing it again changes nothing
- A UTC offset or ``Z`` suffix is always rejected, never silently dropped

Usage:
    pytest tests/unit/test_types_annotations_pbt.py
    HYPOTHESIS_PROFILE=dev pytest tests/unit/test_types_annotations_pbt.py
"""

from __future__ import annotations

from datetime import datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from mixpanel_headless.types import CreateAnnotationParams

API_FORMAT = "%Y-%m-%d %H:%M:%S"
"""The only date form the annotations API accepts."""

datetimes = st.datetimes(
    min_value=datetime(1000, 1, 1), max_value=datetime(9999, 12, 31, 23, 59, 59)
).map(lambda d: d.replace(microsecond=0))
"""Naive datetimes with whole seconds and four-digit years."""


@given(moment=datetimes)
def test_all_spellings_of_a_moment_agree(moment: datetime) -> None:
    """Space and ``T`` spellings, with or without seconds, give the API string."""
    full = moment.strftime(API_FORMAT)
    minute = moment.replace(second=0).strftime(API_FORMAT)
    day = moment.replace(hour=0, minute=0, second=0).strftime(API_FORMAT)
    cases = {
        moment.strftime("%Y-%m-%d %H:%M:%S"): full,
        moment.strftime("%Y-%m-%dT%H:%M:%S"): full,
        moment.strftime("%Y-%m-%d %H:%M"): minute,
        moment.strftime("%Y-%m-%dT%H:%M"): minute,
        moment.strftime("%Y-%m-%d"): day,
    }
    for given_date, expected in cases.items():
        assert CreateAnnotationParams(date=given_date, description="x").date == expected


@given(moment=datetimes)
def test_normalized_date_is_a_fixed_point(moment: datetime) -> None:
    """Feeding a normalized date back in returns it unchanged."""
    once = CreateAnnotationParams(
        date=moment.strftime("%Y-%m-%dT%H:%M"), description="x"
    ).date
    assert CreateAnnotationParams(date=once, description="x").date == once


@given(
    moment=datetimes,
    suffix=st.sampled_from(["Z", "+00:00", "-05:00", "+05:30", "+0100"]),
)
def test_offsets_are_rejected(moment: datetime, suffix: str) -> None:
    """A datetime with a UTC offset is rejected rather than shifted or truncated."""
    with pytest.raises(ValidationError):
        CreateAnnotationParams(
            date=moment.strftime("%Y-%m-%dT%H:%M:%S") + suffix, description="x"
        )
