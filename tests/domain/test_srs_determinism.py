"""Property test: SRS scheduling is deterministic and total (Property 1).

This module isolates **Property 1** from the design's correctness properties so
a failure here points squarely at the determinism/totality contract of
:func:`prep_tracker.domain.srs.schedule` rather than at any of the more specific
SRS rules (which have their own modules).

Property 1 - *Scheduling is deterministic and total*
    For any prior ``ScheduleState``, any ``RecallRating`` and any recording
    date, ``schedule`` returns a result (it never errors) and returns the
    **same** result every time it is called with equal inputs.

**Validates: Requirements 3.1-3.15** - these are the rules ``schedule``
implements; determinism + totality are the umbrella guarantees that the single
pure function honoring all of them always produces one well-defined result for
every valid input.

The arbitrary ``ScheduleState`` is assembled from the shared field strategies
in :mod:`tests.strategies` (the same generators the other SRS property tests
draw from), which deliberately seed the awkward corners - the 1.3 ease-factor
floor, the 1-day interval floor, repetition count 0, and very large intervals -
so determinism and totality are checked right at the boundaries too.

Implemented in Task 2.2 of the implementation plan.
"""

from __future__ import annotations

from datetime import date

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
    """An arbitrary, valid prior ``ScheduleState``.

    Each field is drawn from its shared strategy so every generated state
    satisfies the stored-state invariants (ease factor a 2-dp ``Decimal`` >= 1.3,
    interval >= 1, repetition count >= 0) and inherits the seeded edge cases
    (ease/interval floors, repetition count 0, large intervals, week-boundary
    dates).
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
def test_schedule_is_deterministic_and_total(
    state: ScheduleState, rating: RecallRating, recorded_on: date
) -> None:
    # Feature: interview-prep-tracker, Property 1: Scheduling is deterministic and total
    """schedule never errors and yields equal results for equal inputs."""
    # --- TOTALITY -------------------------------------------------------
    # schedule must return a result (never raise) for ANY valid input. An
    # uncaught exception would already fail the test; wrapping it makes the
    # totality violation explicit and reports the offending input.
    try:
        first = schedule(state, rating, recorded_on)
    except Exception as exc:  # noqa: BLE001 - we intentionally catch everything
        raise AssertionError(
            "schedule raised for a valid input (totality violated): "
            f"{type(exc).__name__}: {exc} "
            f"[state={state!r}, rating={rating!r}, recorded_on={recorded_on!r}]"
        ) from exc

    # The result is always a ScheduleState.
    assert isinstance(first, ScheduleState)

    # --- DETERMINISM ----------------------------------------------------
    # Calling again with the identical inputs returns an equal result.
    # ScheduleState is a frozen dataclass, so == compares all fields.
    second = schedule(state, rating, recorded_on)
    assert second == first

    # Determinism must hold for *equal* inputs, not merely the same object:
    # rebuild a field-for-field equal state and confirm the result is identical.
    equal_state = ScheduleState(
        ease_factor=state.ease_factor,
        interval_days=state.interval_days,
        repetition_count=state.repetition_count,
        next_review_date=state.next_review_date,
    )
    assert schedule(equal_state, rating, recorded_on) == first

    # Repeated calls stay stable across several invocations (no hidden state).
    for _ in range(3):
        assert schedule(state, rating, recorded_on) == first
