"""Property test for the difficulty mix (Property 19).

Property 19 - *Difficulty counts are exact and the three percentages sum to
exactly 100*:

    For any list of records,
    :func:`prep_tracker.domain.dashboard.difficulty_mix` reports a count for
    each of the three Difficulty values that exactly tallies the records of
    that difficulty (0 when none), with all three keys always present. When at
    least one record exists, each percentage equals ``count / total * 100``
    rounded half-up and then adjusted by the allocation rule -- the whole
    difference ``100 - sum`` is added to the largest-count difficulty (ties
    resolved Hard, then Medium, then Easy) -- so the three percentages each lie
    in ``0..100`` and sum to exactly 100. For an empty list, ``percentages`` is
    ``None`` and every count is 0.

**Validates: Requirements 9.1, 9.2, 9.3.**

The test asserts against an **independent oracle** rather than re-running the
implementation's logic: it tallies the counts by hand, then recomputes the
expected percentages by independently rounding each ``count/total*100`` with the
shared :func:`prep_tracker.domain.rounding.round_half_up` (mirroring the Req 9.2
half-up contract without copying production code) and re-declaring the Req 9.3
allocation/tie-break rule locally. A regression in the tally, the rounding, or
the remainder allocation is therefore caught.

The shared :func:`tests.strategies.problem_records` strategy draws difficulties
uniformly from Easy/Medium/Hard, so a generated list mixes all three values
often -- producing totals whose independently rounded shares do not naturally
sum to 100 and so genuinely exercise the remainder-allocation rule -- while the
empty list exercises the Req 9.4 boundary.

Implemented in Task 4.5 of the implementation plan.
"""

from __future__ import annotations

from decimal import Decimal

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.dashboard import difficulty_mix
from prep_tracker.domain.models import Difficulty, ProblemRecord
from prep_tracker.domain.rounding import round_half_up
from tests.strategies import problem_records

# Difficulty values in the order Req 9.1 lists them (Easy, Medium, Hard).
_DIFFICULTIES: tuple[Difficulty, ...] = (
    Difficulty.Easy,
    Difficulty.Medium,
    Difficulty.Hard,
)

# Independent re-statement of the Req 9.3 tie-break for the largest-count
# difficulty: Hard wins, then Medium, then Easy (lower number == preferred).
# Declared here (not imported from the implementation) so the test is a genuine
# oracle.
_TIE_BREAK: dict[Difficulty, int] = {
    Difficulty.Hard: 0,
    Difficulty.Medium: 1,
    Difficulty.Easy: 2,
}


@settings(max_examples=300)
@given(records=st.lists(problem_records(), max_size=30))
def test_difficulty_counts_exact_and_percentages_sum_to_100(
    records: list[ProblemRecord],
) -> None:
    # Feature: interview-prep-tracker, Property 19: Difficulty counts are exact and the three percentages sum to exactly 100
    """Validates: Requirements 9.1, 9.2, 9.3."""
    result = difficulty_mix(records)

    # --- COUNTS (Req 9.1) ----------------------------------------------
    # All three keys are always present, each tallying exactly its records
    # (0 when none), and together they account for every record.
    expected_counts = {
        difficulty: sum(1 for r in records if r.difficulty == difficulty)
        for difficulty in _DIFFICULTIES
    }
    assert set(result.counts.keys()) == set(_DIFFICULTIES)
    for difficulty in _DIFFICULTIES:
        assert result.counts[difficulty] == expected_counts[difficulty]
    assert sum(result.counts.values()) == len(records)

    # --- EMPTY BOUNDARY (Req 9.4) --------------------------------------
    # No records: no percentages are displayed and every count is 0.
    if len(records) == 0:
        assert result.percentages is None
        assert all(count == 0 for count in result.counts.values())
        return

    # --- PERCENTAGES (Req 9.2, 9.3) ------------------------------------
    assert result.percentages is not None

    # Each percentage is a whole number in 0..100 ...
    for percentage in result.percentages.values():
        assert 0 <= percentage <= 100
    # ... and the three sum to exactly 100 (Req 9.3).
    assert sum(result.percentages.values()) == 100

    # --- INDEPENDENT ORACLE for the allocation rule (Req 9.2, 9.3) -----
    # Independently round each count/total*100 half-up (Req 9.2), using Decimal
    # so an exact .5 rounds up correctly.
    total = len(records)
    base = {
        difficulty: round_half_up(
            Decimal(expected_counts[difficulty]) * Decimal(100) / Decimal(total)
        )
        for difficulty in _DIFFICULTIES
    }
    # Allocate the whole rounding difference to the largest-count difficulty,
    # ties broken Hard, then Medium, then Easy (Req 9.3).
    remainder = 100 - sum(base.values())
    largest = min(
        _DIFFICULTIES,
        key=lambda difficulty: (-expected_counts[difficulty], _TIE_BREAK[difficulty]),
    )
    expected = dict(base)
    expected[largest] += remainder

    assert result.percentages == expected
