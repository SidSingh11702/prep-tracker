"""SRS_Engine: spaced-repetition scheduling.

A single pure function computes the next ``ScheduleState`` from the prior
state, a ``RecallRating`` and the date the rating is recorded. No I/O, no clock.

The whole engine is built from the order-of-operations rule in Req 3.15:

1. Determine the new ``Interval`` using the ease factor held **immediately
   before** this rating (``EF0``).
2. Apply this rating's ease-factor adjustment **after** the interval is fixed.
3. Enforce the ease-factor floor (1.3) and the interval floor (1) as the
   **final** computations.
4. Advance ``Next_Review_Date`` by the resulting interval.

All multiplications run in :class:`~decimal.Decimal` so the half-up rounding in
:mod:`prep_tracker.domain.rounding` is exact (ease values are always multiples
of 0.05 and quantize cleanly to 2 dp).

Implemented in Task 2.1 of the implementation plan.
_Requirements: 1.7, 1.8, 3.1-3.15_
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from prep_tracker.domain.models import RecallRating, ScheduleState
from prep_tracker.domain.rounding import quantize_ease, round_half_up

__all__ = ["initial_state", "schedule"]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Initial ease factor for a freshly created problem (Req 1.7).
_DEFAULT_EASE: Decimal = Decimal("2.5")

#: Minimum ease factor; the engine never lets the ease fall below this (Req 3.12).
_EASE_FLOOR: Decimal = Decimal("1.3")

#: Minimum interval in whole days (Req 3.13).
_MIN_INTERVAL: int = 1

#: First_Successful_Review interval ladder, in days (Req 3.4-3.6).
_FIRST_SUCCESS_INTERVAL: dict[RecallRating, int] = {
    RecallRating.Hard: 3,
    RecallRating.Good: 7,
    RecallRating.Easy: 14,
}

#: Per-rating ease-factor adjustment applied after the interval is fixed
#: (Req 3.2, 3.10, 3.11). Good leaves the ease factor unchanged.
_EASE_DELTA: dict[RecallRating, Decimal] = {
    RecallRating.Again: Decimal("-0.20"),
    RecallRating.Hard: Decimal("-0.15"),
    RecallRating.Good: Decimal("0.00"),
    RecallRating.Easy: Decimal("0.15"),
}

#: Easy non-first review multiplies by the ease factor and then this factor
#: (Req 3.9).
_EASY_MULTIPLIER: Decimal = Decimal("1.3")

#: Hard non-first review multiplies the previous interval by this factor
#: (Req 3.7).
_HARD_MULTIPLIER: Decimal = Decimal("1.2")


def initial_state() -> ScheduleState:
    """Return the scheduling state for a brand-new ``Problem_Record``.

    Initializes the ``Ease_Factor`` to 2.5 (quantized to 2 dp) and the
    ``Repetition_Count`` to 0 (Req 1.7). The ``Interval`` and
    ``Next_Review_Date`` are placeholders that carry no meaning until the first
    rating is applied via :func:`schedule`; creation always runs
    ``schedule(initial_state(), rating, today)``, which overwrites both. The
    interval placeholder is 1 to satisfy the ``interval_days >= 1`` invariant,
    and the date placeholder is :data:`datetime.date.min` as an explicit
    "not yet scheduled" sentinel (it is never read by :func:`schedule`).

    Returns:
        A :class:`~prep_tracker.domain.models.ScheduleState` with
        ``ease_factor == Decimal("2.50")`` and ``repetition_count == 0``.
    """
    return ScheduleState(
        ease_factor=quantize_ease(_DEFAULT_EASE),
        interval_days=_MIN_INTERVAL,
        repetition_count=0,
        next_review_date=date.min,
    )


def schedule(
    state: ScheduleState, rating: RecallRating, recorded_on: date
) -> ScheduleState:
    """Compute the next ``ScheduleState`` from a prior state and a rating.

    Pure and deterministic: equal inputs always produce equal outputs, the
    function performs no I/O and reads no clock (the recording date is passed
    in), and it never raises for valid inputs. Used for both creation (Req 1.8)
    and review (Req 5.1) on a single code path.

    A non-``Again`` rating on a state whose ``Repetition_Count`` is 0 is a
    First_Successful_Review (true on creation and after every ``Again`` reset)
    and uses the fixed interval ladder; otherwise the interval grows
    multiplicatively from the pre-rating values.

    Args:
        state: The scheduling state held immediately before this rating. Only
            its ``ease_factor`` (``EF0``), ``interval_days`` (``I0``) and
            ``repetition_count`` (``R0``) are read; its ``next_review_date`` is
            not used.
        rating: The recorded :class:`~prep_tracker.domain.models.RecallRating`.
        recorded_on: The calendar date on which the rating is recorded; the new
            ``Next_Review_Date`` is this date advanced by the resulting interval.

    Returns:
        A new :class:`~prep_tracker.domain.models.ScheduleState` with the
        ``ease_factor`` quantized to 2 dp and floored at 1.3, the
        ``interval_days`` floored at 1, the updated ``repetition_count``, and the
        advanced ``next_review_date``.
    """
    ef0: Decimal = state.ease_factor
    i0: int = state.interval_days
    r0: int = state.repetition_count

    # Step 1 - determine the interval and repetition count using the PRE-rating
    # ease factor EF0 (Req 3.15).
    if rating == RecallRating.Again:
        interval = 1  # Req 3.1
        reps = 0  # Req 3.1 (reset)
    else:
        if r0 == 0:
            # First_Successful_Review: fixed ladder (Req 3.4-3.6).
            interval = _FIRST_SUCCESS_INTERVAL[rating]
        elif rating == RecallRating.Hard:
            interval = round_half_up(Decimal(i0) * _HARD_MULTIPLIER)  # Req 3.7
        elif rating == RecallRating.Good:
            interval = round_half_up(Decimal(i0) * ef0)  # Req 3.8
        else:  # RecallRating.Easy
            interval = round_half_up(Decimal(i0) * ef0 * _EASY_MULTIPLIER)  # Req 3.9
        reps = r0 + 1  # Req 3.3

    # Step 2 - apply the ease-factor adjustment AFTER the interval is fixed
    # (Req 3.2, 3.10, 3.11, 3.15).
    ease = ef0 + _EASE_DELTA[rating]

    # Step 3 - enforce the floors as the FINAL computations (Req 3.12, 3.13, 3.15)
    # and normalize the ease factor to 2 dp (values are multiples of 0.05, so
    # quantizing is exact).
    ease = quantize_ease(max(ease, _EASE_FLOOR))
    interval = max(interval, _MIN_INTERVAL)

    # Step 4 - schedule the next review (Req 3.14).
    next_review_date = recorded_on + timedelta(days=interval)

    return ScheduleState(
        ease_factor=ease,
        interval_days=interval,
        repetition_count=reps,
        next_review_date=next_review_date,
    )
