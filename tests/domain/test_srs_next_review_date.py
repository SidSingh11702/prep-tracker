"""Property test for the next-review-date computation (Property 7).

Property 7 - *Next review date is the recording date advanced by the resulting
interval*:

    For any prior ``ScheduleState``, any ``RecallRating`` and any recording
    date, the resulting ``Next_Review_Date`` equals the recording date plus the
    resulting ``Interval`` in whole days.

**Validates: Requirements 3.14.**

The subtlety this property pins down is *which* date and *which* interval the
engine advances (Req 3.14): the new ``Next_Review_Date`` is the **recording
date** - the day the rating is recorded, passed in as ``recorded_on`` - advanced
by the **resulting** interval the engine just computed. It is *not* the prior
``next_review_date`` carried in the state, and *not* the prior interval.
Generating the prior state's ``next_review_date`` and ``interval_days`` freely,
so they rarely coincide with ``recorded_on`` or the resulting interval, is what
gives the assertion its teeth: a regression that advanced from the stored review
date or reused the old interval would be caught.

Overflow safety: ``schedule`` computes ``recorded_on + timedelta(days=interval)``.
The shared strategies keep this comfortably inside ``date.max`` (year 9999) so
the property stays total without an overflow guard. The prior interval is at
most 10,000 days and the ease factor at most 3.00, so the largest interval the
engine can produce is ``round_half_up(10000 * 3.00 * 1.3) = 39000`` days (an
Easy non-first review) - roughly 107 years. With ``recorded_on`` from
:func:`tests.strategies.dates` (no later than early 2101), the furthest possible
review date is about year 2208 - far below ``date.max`` - so the addition is
always valid for these generators.

Implemented in Task 2.7 of the implementation plan.
"""

from __future__ import annotations

from datetime import date, timedelta

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import RecallRating, ScheduleState
from prep_tracker.domain.srs import schedule
from tests.strategies import (
    dates,
    ease_factors,
    intervals,
    recall_ratings,
    repetition_counts,
)


def schedule_states() -> st.SearchStrategy[ScheduleState]:
    """An arbitrary, valid prior ``ScheduleState`` from the shared strategies.

    Every field is drawn independently within its valid stored range
    (ease factor a 2-dp ``Decimal`` >= 1.3, interval >= 1, repetition count >= 0,
    any calendar date) and inherits the seeded edge cases - the 1.3 ease floor,
    the 1-day interval floor, repetition count 0, large intervals, and
    week-boundary dates. The freely-chosen ``next_review_date`` matters here: it
    is exactly the value the property proves the engine does **not** advance
    from.
    """
    return st.builds(
        ScheduleState,
        ease_factor=ease_factors(),
        interval_days=intervals(),
        repetition_count=repetition_counts(),
        next_review_date=dates(),
    )


@settings(max_examples=200)
@given(
    state=schedule_states(),
    rating=recall_ratings(),
    recorded_on=dates(),
)
def test_next_review_date_is_recording_date_plus_resulting_interval(
    state: ScheduleState, rating: RecallRating, recorded_on: date
) -> None:
    # Feature: interview-prep-tracker, Property 7: Next review date is the recording date advanced by the resulting interval
    """Validates: Requirements 3.14.

    For any prior state, rating, and recording date, the resulting
    Next_Review_Date equals the recording date advanced by the resulting
    Interval in whole days.
    """
    result = schedule(state, rating, recorded_on)

    # Req 3.14: the next review date is the RECORDING date advanced by the
    # RESULTING interval (the interval the engine just computed), in whole days -
    # not the prior next_review_date and not the prior interval.
    assert result.next_review_date == recorded_on + timedelta(
        days=result.interval_days
    )
