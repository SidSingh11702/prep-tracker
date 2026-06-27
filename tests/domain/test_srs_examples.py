"""Unit tests for the SRS_Engine worked examples (Task 2.9).

Pins concrete, hand-computed scheduling outcomes for
:func:`prep_tracker.domain.srs.schedule` and
:func:`prep_tracker.domain.srs.initial_state`. The property tests
(Properties 1-7) prove the *universal* scheduling laws hold across all inputs;
this module complements them by nailing down specific worked examples - the
exact numbers a human can verify by hand - so a regression in the arithmetic,
the rounding mode, or the order of operations fails loudly with a recognizable
value rather than as a vague property shrink.

Every example uses a fixed recording date so the result is fully concrete, and
each pins all three observable outputs that matter for the example (interval,
repetition count, ease factor) plus, in one case, the advanced review date.

The creation cases encode the design's confirmed **"creation = first recorded
rating"** decision (see the implementation plan Overview): creation runs
``schedule(initial_state(), rating, today)``, so the submitted rating is the
first *recorded* rating and its ease-factor delta is applied on top of the
initialized 2.5. The observable consequence pinned below is that the ease factor
after creation is 2.50 only for Good (Easy -> 2.65, Hard -> 2.35, Again -> 2.30).

Requirements covered:
- 3.4: Good First_Successful_Review interval is 7 days.
- 3.8: Good non-first review interval = previous * Ease_Factor, half-up rounded.
- 3.12: Ease_Factor never falls below the 1.3 floor.
Incidentally exercised by the worked examples: 1.7, 1.8, 3.1, 3.5, 3.6, 3.7,
3.9, 3.10, 3.11, 3.14.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from prep_tracker.domain.models import RecallRating, ScheduleState
from prep_tracker.domain.srs import initial_state, schedule

# A fixed recording date so every worked example is fully concrete and the
# advanced Next_Review_Date is a known calendar date.
RECORDED_ON = date(2024, 1, 1)


def _state(ease: str, interval: int, reps: int) -> ScheduleState:
    """Build a prior ``ScheduleState`` for a worked example.

    ``next_review_date`` is set to :data:`datetime.date.min` because
    :func:`schedule` never reads the prior review date - it computes the new one
    from ``recorded_on``. Pinning it to a sentinel makes that independence
    explicit.
    """
    return ScheduleState(
        ease_factor=Decimal(ease),
        interval_days=interval,
        repetition_count=reps,
        next_review_date=date.min,
    )


class TestInitialState:
    """``initial_state()`` seeds a brand-new problem (Req 1.7)."""

    def test_initial_state_values(self) -> None:
        state = initial_state()

        # Ease factor starts at 2.5, carried as the 2-dp form 2.50.
        assert state.ease_factor == Decimal("2.50")
        assert state.ease_factor.as_tuple().exponent == -2
        # Repetition count starts at 0 (no successful review yet).
        assert state.repetition_count == 0
        assert isinstance(state.repetition_count, int)
        # Interval placeholder satisfies the >= 1 invariant; date is the
        # "not yet scheduled" sentinel until the first rating is applied.
        assert state.interval_days == 1
        assert isinstance(state.interval_days, int)
        assert state.next_review_date == date.min


class TestCreation:
    """Creation = ``schedule(initial_state(), rating, today)``.

    EF0 = 2.50, I0 = 1, R0 = 0, so a non-Again rating is a
    First_Successful_Review (fixed ladder) and the rating's ease delta lands on
    top of 2.5. This pins the flagged "creation = first recorded rating"
    decision (Req 1.7, 1.8, 3.1, 3.5, 3.6, 3.10, 3.11).
    """

    @pytest.mark.parametrize(
        ("rating", "expected_interval", "expected_reps", "expected_ease"),
        [
            # Good: ladder 7, ease unchanged at 2.50.
            (RecallRating.Good, 7, 1, Decimal("2.50")),
            # Easy: ladder 14, ease 2.5 + 0.15 = 2.65.
            (RecallRating.Easy, 14, 1, Decimal("2.65")),
            # Hard: ladder 3, ease 2.5 - 0.15 = 2.35.
            (RecallRating.Hard, 3, 1, Decimal("2.35")),
            # Again: interval 1, reps reset to 0, ease 2.5 - 0.20 = 2.30.
            (RecallRating.Again, 1, 0, Decimal("2.30")),
        ],
    )
    def test_creation_outcomes(
        self,
        rating: RecallRating,
        expected_interval: int,
        expected_reps: int,
        expected_ease: Decimal,
    ) -> None:
        result = schedule(initial_state(), rating, RECORDED_ON)

        assert result.interval_days == expected_interval
        assert isinstance(result.interval_days, int)

        assert result.repetition_count == expected_reps
        assert isinstance(result.repetition_count, int)

        assert result.ease_factor == expected_ease
        # The engine always emits the 2-dp form (e.g. 2.50, not 2.5).
        assert result.ease_factor.as_tuple().exponent == -2


class TestFirstSuccessLadder:
    """A non-Again rating at Repetition_Count 0 uses the fixed ladder (Req 3.4-3.6)."""

    def test_good_first_success_is_seven(self) -> None:
        # Req 3.4: a Good first success schedules 7 days out and counts the
        # success (reps 0 -> 1).
        result = schedule(_state("2.5", 1, 0), RecallRating.Good, RECORDED_ON)

        assert result.interval_days == 7
        assert result.repetition_count == 1

    def test_first_success_ignores_carried_interval_and_ease(self) -> None:
        # The ladder depends only on the rating: an outsized prior interval and a
        # non-default ease factor must not change the Good first-success interval.
        result = schedule(_state("1.80", 99, 0), RecallRating.Good, RECORDED_ON)

        assert result.interval_days == 7
        assert result.repetition_count == 1
        # Good leaves the (carried-in 1.80) ease factor unchanged.
        assert result.ease_factor == Decimal("1.80")


class TestNonFirstGrowth:
    """Repetition_Count >= 1: the interval grows multiplicatively (Req 3.7-3.9).

    Anchored on a matured state (ease 2.5, interval 7, reps 1) so the three
    growth rules produce distinct, hand-checkable intervals.
    """

    @pytest.mark.parametrize(
        ("rating", "expected_interval", "expected_ease"),
        [
            # Good: 7 * 2.50 = 17.5 -> half-up 18; ease unchanged (Req 3.8).
            (RecallRating.Good, 18, Decimal("2.50")),
            # Hard: 7 * 1.2 = 8.4 -> half-up 8; ease 2.5 - 0.15 = 2.35 (Req 3.7).
            (RecallRating.Hard, 8, Decimal("2.35")),
            # Easy: 7 * 2.5 * 1.3 = 22.75 -> half-up 23; ease 2.5 + 0.15 = 2.65
            # (Req 3.9).
            (RecallRating.Easy, 23, Decimal("2.65")),
        ],
    )
    def test_growth_outcomes(
        self, rating: RecallRating, expected_interval: int, expected_ease: Decimal
    ) -> None:
        result = schedule(_state("2.5", 7, 1), rating, RECORDED_ON)

        assert result.interval_days == expected_interval
        assert isinstance(result.interval_days, int)
        # Every non-Again success increments the repetition count: 1 -> 2.
        assert result.repetition_count == 2
        assert result.ease_factor == expected_ease
        assert result.ease_factor.as_tuple().exponent == -2


class TestEaseFloor:
    """The ease factor never drops below 1.3, even when a delta would take it lower
    (Req 3.12)."""

    def test_again_from_low_ease_is_floored(self) -> None:
        # 1.4 - 0.20 = 1.20, which is below the floor, so it clamps to 1.30.
        result = schedule(_state("1.4", 10, 3), RecallRating.Again, RECORDED_ON)

        assert result.ease_factor == Decimal("1.30")
        assert result.ease_factor.as_tuple().exponent == -2
        # Again still resets the schedule regardless of the ease clamp.
        assert result.interval_days == 1
        assert result.repetition_count == 0

    def test_hard_at_floor_stays_at_floor(self) -> None:
        # Already at the floor: 1.30 - 0.15 = 1.15 clamps back to 1.30.
        result = schedule(_state("1.30", 5, 2), RecallRating.Hard, RECORDED_ON)

        assert result.ease_factor == Decimal("1.30")
        assert result.ease_factor.as_tuple().exponent == -2
        # Interval still grows by the Hard multiplier: 5 * 1.2 = 6.0 -> 6.
        assert result.interval_days == 6
        assert result.repetition_count == 3


class TestNextReviewDate:
    """The next review date is the recording date advanced by the new interval
    (Req 3.14)."""

    def test_creation_good_advances_seven_days(self) -> None:
        result = schedule(initial_state(), RecallRating.Good, RECORDED_ON)

        assert result.interval_days == 7
        assert result.next_review_date == RECORDED_ON + timedelta(days=7)
        assert result.next_review_date == date(2024, 1, 8)

    def test_growth_good_advances_by_resulting_interval(self) -> None:
        # The advance uses the *resulting* interval (18), not the prior one (7).
        result = schedule(_state("2.5", 7, 1), RecallRating.Good, RECORDED_ON)

        assert result.interval_days == 18
        assert result.next_review_date == RECORDED_ON + timedelta(days=18)
        assert result.next_review_date == date(2024, 1, 19)
