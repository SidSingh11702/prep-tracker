"""Property test for the first-successful-review interval ladder (Property 4).

Property 4 from design.md: a non-``Again`` rating recorded against a state whose
``Repetition_Count`` is 0 - the precondition for a First_Successful_Review, true
on creation (Req 1.8) and after every ``Again`` reset - sets the ``Interval`` to
the fixed ladder value for that rating (Hard -> 3, Good -> 7, Easy -> 14 days)
and increments the ``Repetition_Count`` to exactly 1.

This pins the boundary between the fixed first-success ladder (Req 3.4-3.6) and
the multiplicative growth that takes over once the repetition count is at least 1
(covered separately by Property 5). Holding ``repetition_count`` at 0 while
letting the ease factor, prior interval, and dates vary freely demonstrates that
the first-success interval depends only on the rating - never on the carried-in
interval or ease factor.

Implemented in Task 2.4 of the implementation plan.
_Requirements: 1.8, 3.3, 3.4, 3.5, 3.6_
"""

from __future__ import annotations

from datetime import date

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import RecallRating, ScheduleState
from prep_tracker.domain.srs import schedule

from tests.strategies import dates, ease_factors, intervals

# The fixed First_Successful_Review interval ladder in whole days (Req 3.4-3.6).
_FIRST_SUCCESS_LADDER = {
    RecallRating.Hard: 3,
    RecallRating.Good: 7,
    RecallRating.Easy: 14,
}

# A non-"Again" rating: the precondition for a *successful* first review.
_non_again_ratings = st.sampled_from(
    [RecallRating.Hard, RecallRating.Good, RecallRating.Easy]
)

# A prior state on the first-successful-review boundary: ``repetition_count`` is
# pinned to 0 (creation / post-"Again" reset) while every other field varies
# across its full range, so the assertions show the ladder ignores them.
_first_success_states = st.builds(
    ScheduleState,
    ease_factor=ease_factors(),
    interval_days=intervals(),
    repetition_count=st.just(0),
    next_review_date=dates(),
)


# Feature: interview-prep-tracker, Property 4: First successful review uses the fixed interval ladder and counts the success
@settings(max_examples=100)
@given(
    state=_first_success_states,
    rating=_non_again_ratings,
    recorded_on=dates(),
)
def test_first_successful_review_uses_fixed_ladder_and_counts_success(
    state: ScheduleState, rating: RecallRating, recorded_on: date
) -> None:
    """Validates: Requirements 1.8, 3.3, 3.4, 3.5, 3.6.

    For any state whose Repetition_Count is 0, recording a non-Again rating sets
    the Interval to the fixed ladder value (Hard 3, Good 7, Easy 14) and
    increments the Repetition_Count to 1.
    """
    result = schedule(state, rating, recorded_on)

    # The interval is the fixed ladder value for the rating, independent of the
    # carried-in interval and ease factor (Req 1.8, 3.4-3.6).
    assert result.interval_days == _FIRST_SUCCESS_LADDER[rating]

    # The successful review is counted: repetition_count goes 0 -> 1 (Req 3.3).
    assert result.repetition_count == 1
