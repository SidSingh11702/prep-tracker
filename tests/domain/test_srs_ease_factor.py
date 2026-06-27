"""Property test for the ease-factor adjustment and floor (Property 6).

Property 6 from design.md - *Ease factor adjusts per rating and is then
floored*:

    For any prior state, the resulting ``Ease_Factor`` equals the pre-rating
    ``Ease_Factor`` adjusted by -0.20 (Again), -0.15 (Hard), 0 (Good), or +0.15
    (Easy), and then clamped up to 1.3 if the adjustment fell below it; the
    adjustment is applied only after the new ``Interval`` has been determined.

**Validates: Requirements 3.2, 3.10, 3.11, 3.12, 3.15.**

The test recomputes the expected ease factor **independently** of the engine
from an oracle delta map (it does *not* import the engine's internal delta
table), then asserts the engine agrees. Three things are checked on every
example:

1. **Equality** - the resulting ease equals ``quantize_ease(max(EF0 + delta,
   1.3))``, i.e. the pre-rating ease (``EF0``, Req 3.15) shifted by the
   per-rating delta (Req 3.2/3.10/3.11) and floored (Req 3.12). Because the
   expected value is built from the *pre-rating* ease, this equality also
   pins the order-of-operations rule that the adjustment acts on the value held
   *before* the rating (Req 3.15); the interval ordering itself is covered by
   Property 5.
2. **Floor invariant** - the resulting ease is always >= 1.3 (Req 3.12).
3. **No spurious clamping** - when ``EF0 + delta`` is already at/above 1.3 the
   result equals that adjusted value exactly; when it falls below, the result is
   pinned to exactly ``1.30``. The shared ``ease_factors()`` strategy seeds the
   1.30 floor, and the Again/Hard deltas push it under 1.3, so the clamp branch
   is exercised.

Implemented in Task 2.6 of the implementation plan.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import RecallRating, ScheduleState
from prep_tracker.domain.rounding import quantize_ease
from prep_tracker.domain.srs import schedule
from tests.strategies import (
    dates,
    ease_factors,
    intervals,
    recall_ratings,
    repetition_counts,
)

# Independent oracle for the per-rating ease-factor adjustment (Req 3.2, 3.10,
# 3.11). Defined here in the test rather than imported from the engine so the
# property checks the engine against an external expectation: Again -0.20,
# Hard -0.15, Good unchanged, Easy +0.15.
_EXPECTED_DELTA: dict[RecallRating, Decimal] = {
    RecallRating.Again: Decimal("-0.20"),
    RecallRating.Hard: Decimal("-0.15"),
    RecallRating.Good: Decimal("0.00"),
    RecallRating.Easy: Decimal("0.15"),
}

#: The ease-factor floor (Req 3.12).
_EASE_FLOOR = Decimal("1.3")


def schedule_states() -> st.SearchStrategy[ScheduleState]:
    """An arbitrary, valid prior ``ScheduleState``.

    Each field is drawn from its shared strategy so every generated state
    satisfies the stored-state invariants (ease factor a 2-dp ``Decimal`` >= 1.3,
    interval >= 1, repetition count >= 0) and inherits the seeded edge cases -
    crucially the 1.30 ease-factor floor, which (with the Again/Hard deltas)
    drives the ease below 1.3 and exercises the clamp branch.
    """
    return st.builds(
        ScheduleState,
        ease_factor=ease_factors(),
        interval_days=intervals(),
        repetition_count=repetition_counts(),
        next_review_date=dates(),
    )


# Feature: interview-prep-tracker, Property 6: Ease factor adjusts per rating and is then floored
@settings(max_examples=200)
@given(
    state=schedule_states(),
    rating=recall_ratings(),
    recorded_on=dates(),
)
def test_ease_factor_adjusts_per_rating_then_floored(
    state: ScheduleState, rating: RecallRating, recorded_on: date
) -> None:
    """Validates: Requirements 3.2, 3.10, 3.11, 3.12, 3.15.

    The resulting ease factor is the pre-rating ease adjusted by the rating's
    delta and then floored at 1.3.
    """
    result = schedule(state, rating, recorded_on)

    # Recompute the expectation INDEPENDENTLY from the pre-rating ease (EF0,
    # Req 3.15): shift by the per-rating delta (Req 3.2/3.10/3.11) ...
    raw = state.ease_factor + _EXPECTED_DELTA[rating]
    # ... then clamp up to the 1.3 floor (Req 3.12) and normalize to 2 dp to
    # match the engine's stored form.
    expected = quantize_ease(max(raw, _EASE_FLOOR))

    # Core equality: the engine's ease factor matches the oracle (Decimal ==
    # compares numerically, so 2-dp scale differences do not matter).
    assert result.ease_factor == expected

    # The floor invariant holds directly on the result (Req 3.12).
    assert result.ease_factor >= _EASE_FLOOR

    # No spurious clamping: at/above the floor the adjusted value is kept
    # verbatim; below the floor it is pinned to exactly 1.30 (Req 3.12).
    if raw >= _EASE_FLOOR:
        assert result.ease_factor == quantize_ease(raw)
    else:
        assert result.ease_factor == Decimal("1.30")
