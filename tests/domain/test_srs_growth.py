"""Property test for multiplicative interval growth (Property 5).

Property 5 from design.md - *Later successes grow the interval multiplicatively
from the pre-rating ease factor*:

    For any state whose ``Repetition_Count`` is at least 1, the new ``Interval``
    equals the previous ``Interval`` multiplied by 1.2 (Hard), by the pre-rating
    ``Ease_Factor`` (Good), or by the pre-rating ``Ease_Factor`` and then 1.3
    (Easy), rounded to the nearest whole day with exact halves rounded up, and
    the ``Repetition_Count`` increments by 1.

**Validates: Requirements 3.3, 3.7, 3.8, 3.9, 3.15**

This pins the multiplicative-growth branch that takes over once a problem is
past its First_Successful_Review (``repetition_count == 0`` is the ladder branch
covered by Property 4). Two things matter here and are asserted independently of
the engine:

* The expected interval is recomputed from scratch using the **same** half-up
  rounding contract the engine uses (:func:`round_half_up` over ``Decimal``
  arithmetic), so the test is not a tautology against the implementation.
* The growth multiplier for Good/Easy is the ease factor held **before** this
  rating (``state.ease_factor``), never the post-rating value the engine returns
  (Req 3.15). Using ``state.ease_factor`` in the expected value is what pins the
  pre-rating ordering.

The ``repetition_count`` is drawn from ``[1, 500]`` (never 0) so every generated
state is genuinely on the multiplicative branch, while the ease factor, prior
interval (including the very large intervals the shared strategy seeds, which
stress the half-up rounding) and dates vary freely.

Implemented in Task 2.5 of the implementation plan.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import RecallRating, ScheduleState
from prep_tracker.domain.rounding import round_half_up
from prep_tracker.domain.srs import schedule

from tests.strategies import dates, ease_factors, intervals

# The non-first-review growth multipliers fixed by the spec (Req 3.7, 3.9).
_HARD_MULTIPLIER = Decimal("1.2")  # Hard: previous interval * 1.2
_EASY_MULTIPLIER = Decimal("1.3")  # Easy: previous interval * EF0 * 1.3

# A non-"Again" rating: the precondition for a *successful* review.
_non_again_ratings = st.sampled_from(
    [RecallRating.Hard, RecallRating.Good, RecallRating.Easy]
)

# A prior state on the multiplicative-growth branch: ``repetition_count`` is at
# least 1 (so it is NOT a First_Successful_Review) while every other field
# varies across its full range. Drawing the count from [1, 500] - rather than
# the shared ``repetition_counts()`` strategy, which seeds 0 - keeps every
# generated state strictly on the growth branch.
_later_success_states = st.builds(
    ScheduleState,
    ease_factor=ease_factors(),
    interval_days=intervals(),
    repetition_count=st.integers(min_value=1, max_value=500),
    next_review_date=dates(),
)


def _expected_interval(state: ScheduleState, rating: RecallRating) -> int:
    """Recompute the grown interval independently of the engine.

    Uses the same half-up rounding contract (:func:`round_half_up` over
    ``Decimal``) and the **pre-rating** ease factor (``state.ease_factor``,
    Req 3.15), then applies the 1-day interval floor (Req 3.13) that the engine
    enforces as its final computation.
    """
    i0 = Decimal(state.interval_days)
    if rating == RecallRating.Hard:
        grown = round_half_up(i0 * _HARD_MULTIPLIER)  # Req 3.7
    elif rating == RecallRating.Good:
        grown = round_half_up(i0 * state.ease_factor)  # Req 3.8 (pre-rating EF)
    else:  # RecallRating.Easy
        grown = round_half_up(i0 * state.ease_factor * _EASY_MULTIPLIER)  # Req 3.9
    return max(grown, 1)  # interval floor (Req 3.13)


# Feature: interview-prep-tracker, Property 5: Later successes grow the interval multiplicatively from the pre-rating ease factor
@settings(max_examples=200)
@given(
    state=_later_success_states,
    rating=_non_again_ratings,
    recorded_on=dates(),
)
def test_later_success_grows_interval_multiplicatively(
    state: ScheduleState, rating: RecallRating, recorded_on: date
) -> None:
    """Validates: Requirements 3.3, 3.7, 3.8, 3.9, 3.15.

    For any state whose Repetition_Count is at least 1, recording a non-Again
    rating grows the Interval multiplicatively from the previous Interval and the
    pre-rating Ease_Factor (Hard x1.2; Good xEF0; Easy xEF0x1.3), half-up rounded,
    and increments the Repetition_Count by 1.
    """
    result = schedule(state, rating, recorded_on)

    # The new interval is the multiplicatively grown value computed from the
    # PRE-rating interval and ease factor with the shared half-up rounding
    # (Req 3.7, 3.8, 3.9, 3.15).
    assert result.interval_days == _expected_interval(state, rating)

    # The successful review is counted: repetition_count increments by 1
    # (Req 3.3) - it is not reset on the growth branch.
    assert result.repetition_count == state.repetition_count + 1
