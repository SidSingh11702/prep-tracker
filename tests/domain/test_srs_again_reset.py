"""Property test for the SRS_Engine "Again" reset (Property 3).

Property 3 - "Again" resets the schedule:

    For any prior state, recording a ``Recall_Rating`` of ``Again`` sets the
    ``Interval`` to exactly 1 day and resets the ``Repetition_Count`` to 0.

Validates: Requirements 3.1.

This module is deliberately narrow: it pins only the reset behaviour of the
``Again`` rating. The pre-rating state is generated freely from the shared
strategies (any valid ease factor, any interval, any repetition count, any
date) so the reset is shown to hold regardless of where the problem was in its
schedule - a brand-new problem, a long-matured one with a large interval and
high repetition count, or anything in between. The resulting ``Next_Review_Date``
is intentionally *not* asserted here; that calendar-advance behaviour is the
subject of Property 7's own test, keeping this test focused on the reset.

Implemented in Task 2.3 of the implementation plan.
"""

from __future__ import annotations

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import RecallRating, ScheduleState
from prep_tracker.domain.srs import schedule
from tests.strategies import dates, ease_factors, intervals, repetition_counts


def schedule_states() -> st.SearchStrategy[ScheduleState]:
    """An arbitrary prior ``ScheduleState`` drawn from the shared strategies.

    Each field is generated independently within its valid stored range:
    ``ease_factor`` is a 2-dp ``Decimal`` >= 1.3, ``interval_days`` >= 1,
    ``repetition_count`` >= 0, and ``next_review_date`` is any calendar date.
    The field strategies seed their own edge cases (the 1.3 ease floor, the
    1-day interval floor, repetition count 0, week-boundary dates), so the
    prior state covers the corners of the input space without this test
    enumerating them by hand.
    """
    return st.builds(
        ScheduleState,
        ease_factor=ease_factors(),
        interval_days=intervals(),
        repetition_count=repetition_counts(),
        next_review_date=dates(),
    )


@settings(max_examples=100)
@given(state=schedule_states(), recorded_on=dates())
def test_again_resets_interval_and_repetition_count(
    state: ScheduleState, recorded_on
) -> None:
    # Feature: interview-prep-tracker, Property 3: "Again" resets the schedule
    result = schedule(state, RecallRating.Again, recorded_on)

    # Req 3.1: an "Again" rating sets the interval to exactly 1 day ...
    assert result.interval_days == 1
    # ... and resets the repetition count to 0, from any prior state.
    assert result.repetition_count == 0
