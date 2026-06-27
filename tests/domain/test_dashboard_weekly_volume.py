"""Property test for weekly volume (Property 20).

Property 20 - *Weekly volume is eight correct Monday-anchored buckets*:

    For any set of records and any current date,
    :func:`prep_tracker.domain.dashboard.weekly_volume` returns exactly 8
    weekly buckets ordered oldest week first -- the in-progress local week
    (the week containing ``today``) and the 7 immediately preceding
    Monday-to-Sunday weeks -- each bucket starting on a Monday. Each bucket's
    count equals the number of records whose local ``created_date`` falls in
    that Monday-to-Sunday week (0 when none), and records whose ``created_date``
    lies outside the 8-week window are excluded -- so the 8 counts together sum
    to exactly the number of records inside the window.

**Validates: Requirements 10.1, 10.5.**

The test asserts against an **independent oracle** rather than re-running the
implementation's logic: it recomputes the eight expected Monday week-starts from
scratch (``monday_of_today`` and the seven preceding Mondays, oldest first) and
independently re-derives each bucket's expected count by snapping every record's
``created_date`` to its own Monday and matching it against those week-starts. A
regression in the window, the Monday anchoring, the ordering, or the bucketing
is therefore caught.

The shared :func:`tests.strategies.problem_records` strategy seeds week-boundary
``created_date`` values (Mondays and Sundays), and :func:`tests.strategies.dates`
likewise seeds Monday/Sunday values for ``today`` -- so the Monday-anchored
bucketing is exercised on the exact boundary days rather than by luck, including
records that land just inside and just outside the trailing window.

Implemented in Task 4.7 of the implementation plan.
"""

from __future__ import annotations

from datetime import date, timedelta

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.dashboard import WeekCount, weekly_volume
from prep_tracker.domain.models import ProblemRecord
from tests.strategies import dates, problem_records

# The volume report always spans the in-progress week plus the 7 preceding
# weeks (Req 10.1). Declared here (not imported from the implementation) so the
# test is a genuine oracle for the fixed window size.
_WEEKS = 8


def _monday_of(day: date) -> date:
    """Snap a date back to the Monday that begins its calendar week.

    ``date.weekday()`` is 0 for Monday through 6 for Sunday, so subtracting it
    yields the Monday of the Monday-to-Sunday week containing ``day`` (Req 10.1),
    independently of the implementation's own bucketing.
    """
    return day - timedelta(days=day.weekday())


@settings(max_examples=200)
@given(records=st.lists(problem_records(), max_size=40), today=dates())
def test_weekly_volume_is_eight_monday_anchored_buckets(
    records: list[ProblemRecord],
    today: date,
) -> None:
    # Feature: interview-prep-tracker, Property 20: Weekly volume is eight correct Monday-anchored buckets
    """Validates: Requirements 10.1, 10.5."""
    result = weekly_volume(records, today)

    # --- STRUCTURE (Req 10.1) ------------------------------------------
    # Exactly 8 buckets, ordered oldest week first.
    assert len(result) == _WEEKS
    assert all(isinstance(bucket, WeekCount) for bucket in result)

    # Independently recompute the expected week-start Mondays: the Monday of the
    # week containing ``today`` and the 7 preceding Mondays, oldest first.
    monday_of_today = _monday_of(today)
    expected_starts = [
        monday_of_today - timedelta(weeks=k) for k in range(_WEEKS - 1, -1, -1)
    ]

    # The buckets are exactly those week-starts, in oldest-first order. This one
    # equality confirms Monday-anchoring, the count of 8, the in-progress-week +
    # 7-preceding window, and the ordering all at once.
    assert [bucket.week_start for bucket in result] == expected_starts

    # Every reported week-start really is a Monday (weekday() == 0).
    for bucket in result:
        assert bucket.week_start.weekday() == 0

    # --- COUNTS (Req 10.1, 10.5) ---------------------------------------
    # Independent oracle: a record belongs to the bucket whose Monday begins the
    # week containing its local created_date.
    window = set(expected_starts)
    for bucket in result:
        expected_count = sum(
            1 for r in records if _monday_of(r.created_date) == bucket.week_start
        )
        assert bucket.count == expected_count
        # Counts are never negative; a week with no matching record reads 0
        # (Req 10.5).
        assert bucket.count >= 0
        if expected_count == 0:
            assert bucket.count == 0

    # --- WINDOW EXCLUSION (Req 10.1) -----------------------------------
    # Records whose created_date falls outside the 8-week window are ignored, so
    # the 8 counts sum to exactly the number of in-window records.
    in_window = sum(1 for r in records if _monday_of(r.created_date) in window)
    assert sum(bucket.count for bucket in result) == in_window
