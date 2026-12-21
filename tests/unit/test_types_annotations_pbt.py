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

datetimes = st.datetimes(
    min_value=datetime(1, 1, 1), max_value=datetime(9999, 12, 31, 23, 59, 59)
).map(lambda d: d.replace(microsecond=0))
"""Naive datetimes with whole seconds, years 1 through 9999."""


def _api(moment: datetime) -> str:
    """Format ``moment`` as the API string with a zero-padded four-digit year.

    ``strftime("%Y")`` does not zero-pad years below 1000 on Linux (glibc),
    so the expected value is built by hand.

    Args:
        moment: The datetime to format.

    Returns:
        ``YYYY-MM-DD HH:MM:SS``.
    """
    return (
        f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d} "
        f"{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d}"
    )


@given(moment=datetimes)
def test_all_spellings_of_a_moment_agree(moment: datetime) -> None:
    """Space and ``T`` spellings, with or without seconds, give the API string."""
    full = _api(moment)
    minute = _api(moment.replace(second=0))
    day = _api(moment.replace(hour=0, minute=0, second=0))
    cases = {
        full: full,
        full.replace(" ", "T"): full,
        minute[:16]: minute,
        minute[:16].replace(" ", "T"): minute,
        day[:10]: day,
    }
    for given_date, expected in cases.items():
        assert CreateAnnotationParams(date=given_date, description="x").date == expected


@given(moment=datetimes)
def test_normalized_date_is_a_fixed_point(moment: datetime) -> None:
    """Feeding a normalized date back in returns it unchanged."""
    once = CreateAnnotationParams(
        date=_api(moment)[:16].replace(" ", "T"), description="x"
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
            date=_api(moment).replace(" ", "T") + suffix, description="x"
        )
