"""Property test for weak-pattern selection (Property 18).

Property 18 - *The weak pattern is the lowest-confidence pattern with
lexicographic tie-break*:

    For any set of records containing at least one non-empty Pattern, the
    identified weak Pattern has the minimum confidence value, and among Patterns
    tied for the minimum it is the first in ascending lexicographic order. With
    no non-empty-Pattern records, the weak Pattern is ``None``.

**Validates: Requirements 8.4, 8.5.**

Both :func:`prep_tracker.domain.dashboard.weak_pattern` and the
``weak_pattern`` field of :func:`prep_tracker.domain.dashboard.pattern_coverage`
share a single definition, so this module pins both and asserts they agree on
every input - a regression that let them diverge would be caught.

The oracle below is computed **independently** of the implementation: it
re-derives each Pattern's confidence from scratch (group the non-empty-Pattern
records, map each record's most-recent rating with {Again:0, Hard:33, Good:67,
Easy:100}, take the half-up-rounded mean) and then selects the
lexicographically-smallest name among the lowest-confidence Patterns. It uses
the same ``round_half_up`` + ``Decimal`` arithmetic as the production code so an
exact ``.5`` mean rounds identically and the two confidence values always match
to the integer.

The shared ``problem_records()`` strategy draws Patterns from a small fixed pool
(plus the empty string and arbitrary text), so a list of records naturally
produces Patterns that tie on confidence - exercising the lexicographic
tie-break (Req 8.5) - as well as lists with no non-empty Pattern at all
(exercising the ``None`` result).

Implemented in Task 4.3 of the implementation plan.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.dashboard import pattern_coverage, weak_pattern
from prep_tracker.domain.models import ProblemRecord, RecallRating
from prep_tracker.domain.rounding import round_half_up
from tests.strategies import problem_records

# Independent copy of the Req 8.2 rating -> confidence map. Kept separate from
# the implementation's private ``_RATING_CONFIDENCE`` so this test confirms the
# mapping rather than reusing the value under test.
_CONFIDENCE: dict[RecallRating, int] = {
    RecallRating.Again: 0,
    RecallRating.Hard: 33,
    RecallRating.Good: 67,
    RecallRating.Easy: 100,
}


def _expected_confidences(records: Iterable[ProblemRecord]) -> dict[str, int]:
    """Re-derive per-Pattern confidence from scratch (the independent oracle).

    Groups records by their non-empty Pattern (empty Patterns are excluded per
    Req 8.6), sums the mapped most-recent ratings, and rounds the mean half-up
    to a whole number using the same ``Decimal`` arithmetic as the production
    code so the two confidence values agree exactly (including an exact ``.5``).
    """
    totals: dict[str, int] = defaultdict(int)
    sizes: dict[str, int] = defaultdict(int)
    for record in records:
        if record.pattern == "":
            continue
        totals[record.pattern] += _CONFIDENCE[record.most_recent_rating]
        sizes[record.pattern] += 1
    return {
        pattern: round_half_up(Decimal(totals[pattern]) / Decimal(sizes[pattern]))
        for pattern in sizes
    }


@settings(max_examples=200)
@given(records=st.lists(problem_records(), max_size=30))
def test_weak_pattern_is_lowest_confidence_with_lexicographic_tiebreak(
    records: list[ProblemRecord],
) -> None:
    # Feature: interview-prep-tracker, Property 18: The weak pattern is the lowest-confidence pattern with lexicographic tie-break
    """Validates: Requirements 8.4, 8.5.

    The weak Pattern is the lowest-confidence Pattern; ties are broken by
    ascending lexicographic name; ``None`` when no non-empty-Pattern record
    exists.
    """
    result_wp = weak_pattern(records)

    # weak_pattern() and pattern_coverage().weak_pattern share one definition;
    # they must never diverge for any input.
    assert result_wp == pattern_coverage(records).weak_pattern

    conf = _expected_confidences(records)

    if not conf:
        # No record has a non-empty Pattern -> there is no weak Pattern
        # (Req 8.4 applies only when at least one Pattern has a record).
        assert result_wp is None
        return

    # Req 8.4: the weak Pattern has the minimum confidence. Req 8.5: ties are
    # broken by ascending lexicographic name, so the expected weak Pattern is
    # the smallest name among those sharing the minimum confidence.
    min_conf = min(conf.values())
    candidates = sorted(p for p in conf if conf[p] == min_conf)
    expected = candidates[0]
    assert result_wp == expected

    # Strengthen the check independently of the exact equality above:
    # the result really is a lowest-confidence Pattern...
    assert conf[result_wp] == min_conf
    # ...and it is lexicographically not greater than any other Pattern tied for
    # that lowest confidence (i.e. it is the smallest tied name).
    for tied in candidates:
        assert result_wp <= tied
