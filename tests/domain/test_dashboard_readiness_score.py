"""Property test for the readiness score (Property 22).

Property 22 - *Readiness is the bounded half-up-rounded weighted sum of its
components*:

    For any set of records and any current date, each of the coverage (mean of
    the per-Pattern confidence values), difficulty (percentage of records whose
    Problem_Difficulty is Medium or Hard) and volume (the smaller of 100 and the
    trailing-4-week count divided by 40 times 100) components lies in ``0..100``,
    and :func:`prep_tracker.domain.dashboard.readiness` returns a
    Readiness_Score that is a whole number in ``0..100`` equal to
    ``0.5*coverage + 0.3*difficulty + 0.2*volume`` combined without intermediate
    rounding and then rounded half-up. With no records the score is 0.

**Validates: Requirements 11.1, 11.2, 11.3, 11.4, 11.5.**

The test asserts against an **independent oracle** rather than re-running the
implementation's weighted-sum logic. The component *formulas* are recomputed
here from scratch -- coverage as the mean of the per-Pattern confidences,
difficulty as ``challenging * 100 / total`` and volume as
``min(100, recent / 40 * 100)`` -- and the weighted sum is re-formed locally
with the readiness weights and the shared
:func:`prep_tracker.domain.rounding.round_half_up`. The two already
property-tested building blocks ``pattern_coverage`` (Property 17) and
``weekly_volume`` (Property 20) are reused as the sources of the per-Pattern
confidences and the trailing-week buckets respectively: the spec defines the
coverage and volume components in terms of exactly those computations, so
deriving the oracle from them mirrors the requirement, and the *new* logic under
test here is the weighted sum, the half-up rounding, and the difficulty/volume
component formulas, which the oracle re-derives explicitly. Because the oracle
re-forms the identical exact-``Decimal`` expressions, the stored components and
the score are checked for exact equality.

The shared :func:`tests.strategies.problem_records` strategy seeds colliding
patterns (so coverage averages several Pattern confidences), a uniform
difficulty mix (so the Medium-or-Hard percentage spans ``0..100``) and
week-boundary ``created_date`` values, while :func:`tests.strategies.dates`
seeds Monday/Sunday values for ``today`` -- together exercising the trailing
4-week volume window and the exact-half rounding of the weighted sum. The empty
list exercises the Req 11.9 score-0 boundary.

Implemented in Task 4.10 of the implementation plan.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.dashboard import pattern_coverage, readiness, weekly_volume
from prep_tracker.domain.models import Difficulty, ProblemRecord
from prep_tracker.domain.rounding import round_half_up
from tests.strategies import dates, problem_records

# The readiness component weights (Req 11.2). Declared here as exact Decimals
# (not imported from the implementation) so the test is a genuine oracle for the
# weighted sum.
_COVERAGE_WEIGHT = Decimal("0.5")
_DIFFICULTY_WEIGHT = Decimal("0.3")
_VOLUME_WEIGHT = Decimal("0.2")

# The volume component looks back over the trailing 4 calendar weeks -- the last
# 4 of weekly_volume's 8 Monday-anchored buckets -- and saturates at a target of
# 40 problems over that window (Req 11.5).
_VOLUME_WEEKS = 4
_VOLUME_TARGET = 40

# A record counts toward the difficulty component when its Problem_Difficulty is
# Medium or Hard (Req 11.4). Re-stated here so the test does not lean on the
# implementation's own constant.
_CHALLENGING = frozenset({Difficulty.Medium, Difficulty.Hard})


@settings(max_examples=200)
@given(records=st.lists(problem_records(), max_size=30), today=dates())
def test_readiness_is_bounded_half_up_weighted_sum(
    records: list[ProblemRecord],
    today: date,
) -> None:
    # Feature: interview-prep-tracker, Property 22: Readiness is the bounded half-up-rounded weighted sum of its components
    """Validates: Requirements 11.1, 11.2, 11.3, 11.4, 11.5."""
    result = readiness(records, today)

    # --- BOUNDS (Req 11.1) ---------------------------------------------
    # The Readiness_Score is always a whole number in 0..100.
    assert isinstance(result.score, int)
    assert 0 <= result.score <= 100

    # --- EMPTY BOUNDARY (Req 11.9, as it bears on the score) -----------
    # No records -> score 0 and the empty-state callout (the focus selection
    # itself is Property 23 / Task 4.11's concern).
    if not records:
        assert result.score == 0
        assert result.focus_kind == "none"
        return

    # --- INDEPENDENT ORACLE for the components (Req 11.3, 11.4, 11.5) --
    # coverage (Req 11.3): mean of the per-Pattern confidence values, left
    # unrounded; the mean of no Pattern confidences is 0. pattern_coverage is
    # reused as the confidence source (validated independently by Property 17).
    confidences = pattern_coverage(records).confidences
    coverage = (
        Decimal(sum(confidences.values())) / Decimal(len(confidences))
        if confidences
        else Decimal(0)
    )

    # difficulty (Req 11.4): percentage of records that are Medium or Hard.
    total = len(records)
    challenging = sum(1 for r in records if r.difficulty in _CHALLENGING)
    difficulty = Decimal(challenging) * Decimal(100) / Decimal(total)

    # volume (Req 11.5): min(100, trailing-4-week count / 40 * 100). The trailing
    # 4 weeks are the last 4 of weekly_volume's 8 Monday-anchored buckets
    # (validated independently by Property 20).
    recent_count = sum(
        bucket.count for bucket in weekly_volume(records, today)[-_VOLUME_WEEKS:]
    )
    volume = min(
        Decimal(100),
        Decimal(recent_count) / Decimal(_VOLUME_TARGET) * Decimal(100),
    )

    # Each component is expressed on a 0..100 scale (Req 11.2-11.5).
    assert Decimal(0) <= coverage <= Decimal(100)
    assert Decimal(0) <= difficulty <= Decimal(100)
    assert Decimal(0) <= volume <= Decimal(100)

    # The stored components match the oracle exactly (exact Decimals): this
    # pins the coverage/difficulty/volume formulas (Req 11.3, 11.4, 11.5).
    assert result.coverage == coverage
    assert result.difficulty == difficulty
    assert result.volume == volume

    # --- WEIGHTED SUM + ROUNDING (Req 11.1, 11.2) ----------------------
    # Combine the components with no intermediate rounding, then round half-up.
    expected_score = round_half_up(
        _COVERAGE_WEIGHT * coverage
        + _DIFFICULTY_WEIGHT * difficulty
        + _VOLUME_WEIGHT * volume
    )
    assert result.score == expected_score
