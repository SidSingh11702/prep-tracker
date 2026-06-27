"""Property test for pattern confidence (Property 17).

Property 17 - *Pattern confidence is the bounded rounded mean, excluding empty
patterns*:

    For any list of records, :func:`prep_tracker.domain.dashboard.pattern_coverage`
    groups only the records whose Pattern is non-empty; each reported Pattern's
    count equals the number of its records, and each confidence is a whole
    number from 0 to 100 equal to the half-up-rounded mean of that Pattern's
    most-recent ratings mapped to ``{Again: 0, Hard: 33, Good: 67, Easy: 100}``.
    No empty Pattern appears anywhere in the coverage output.

**Validates: Requirements 8.1, 8.2, 8.3, 8.6.**

The test asserts against an **independent oracle** rather than re-running the
implementation's logic: it regroups the records by hand, re-declares the Req 8.2
rating->value map locally, and recomputes each expected count and confidence.
Computing the mean as ``Decimal(sum) / Decimal(count)`` and rounding with the
shared :func:`prep_tracker.domain.rounding.round_half_up` mirrors the production
rounding *contract* (exact half-up of an exact ``.5``) without copying the
production *code*, so a regression in either the grouping, the mapping, or the
rounding is caught.

The shared :func:`tests.strategies.problem_records` strategy deliberately draws
patterns from a small fixed pool (plus the empty string and arbitrary text), so
a generated list collides on patterns often -- producing real multi-record
groups whose means actually need rounding -- and exercises the empty-Pattern
exclusion rule (Req 8.6) on most examples rather than by luck.

Implemented in Task 4.2 of the implementation plan.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.dashboard import pattern_coverage
from prep_tracker.domain.models import ProblemRecord, RecallRating
from prep_tracker.domain.rounding import round_half_up
from tests.strategies import problem_records

# Independent re-statement of the Req 8.2 most-recent-rating -> confidence map.
# Declared here (not imported from the implementation) so the test is a genuine
# oracle: a change to the production mapping cannot silently pass through.
_RATING_VALUE: dict[RecallRating, int] = {
    RecallRating.Again: 0,
    RecallRating.Hard: 33,
    RecallRating.Good: 67,
    RecallRating.Easy: 100,
}


@settings(max_examples=300)
@given(records=st.lists(problem_records(), max_size=30))
def test_pattern_confidence_is_bounded_rounded_mean_excluding_empty(
    records: list[ProblemRecord],
) -> None:
    # Feature: interview-prep-tracker, Property 17: Pattern confidence is the bounded rounded mean, excluding empty patterns
    """Validates: Requirements 8.1, 8.2, 8.3, 8.6."""
    result = pattern_coverage(records)

    # --- INDEPENDENT ORACLE --------------------------------------------
    # Group ONLY non-empty-pattern records (Req 8.6) by their exact pattern.
    groups: dict[str, list[ProblemRecord]] = defaultdict(list)
    for record in records:
        if record.pattern != "":
            groups[record.pattern].append(record)

    expected_counts = {pattern: len(group) for pattern, group in groups.items()}
    expected_confidences = {
        pattern: round_half_up(
            Decimal(sum(_RATING_VALUE[r.most_recent_rating] for r in group))
            / Decimal(len(group))
        )
        for pattern, group in groups.items()
    }

    # --- COUNTS (Req 8.1) ----------------------------------------------
    # Exactly the non-empty patterns appear, each counting its own records.
    assert set(result.counts.keys()) == set(groups.keys())
    for pattern, expected in expected_counts.items():
        assert result.counts[pattern] == expected

    # --- CONFIDENCES (Req 8.2, 8.3) ------------------------------------
    # Same key set as the counts, each the half-up-rounded mean of mapped
    # most-recent ratings.
    assert set(result.confidences.keys()) == set(groups.keys())
    for pattern, expected in expected_confidences.items():
        assert result.confidences[pattern] == expected

    # --- BOUNDS: every confidence is a whole number in 0..100 (Req 8.3) -
    for value in result.confidences.values():
        assert 0 <= value <= 100

    # --- EMPTY-PATTERN EXCLUSION (Req 8.6) -----------------------------
    # No empty-Pattern key leaks into either mapping...
    assert "" not in result.counts
    assert "" not in result.confidences
    # ...and empty-Pattern records contribute nothing: the reported counts sum
    # to exactly the number of records whose Pattern is non-empty.
    non_empty_total = sum(1 for r in records if r.pattern != "")
    assert sum(result.counts.values()) == non_empty_total
