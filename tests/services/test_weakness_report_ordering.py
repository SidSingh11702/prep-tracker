"""Property test for weakness-report ordering (Optional Property 15.2).

This module isolates the ordering guarantee of
:func:`~prep_tracker.services.weakness_report.weakness_report` (Requirement 15.2)
so a failure here points squarely at the *ordering* of the report rather than at
the per-Pattern failure-rate arithmetic (Req 15.1) or the empty-report indication
(Req 15.3). Those are checked here too, but only as an **independent oracle** that
strengthens the ordering property: a list can be "sorted" by the wrong key, so the
test also pins down *which rows* the report contains and *what values* they carry.

Optional Property (15.2) - *the weakness report is ordered by failure rate desc,
then count desc, then name asc*
    For any list of ``ProblemRecord``, ``weakness_report`` returns rows ordered so
    that for every adjacent pair ``(a, b)``::

        (-a.failure_rate, -a.total, a.pattern) <= (-b.failure_rate, -b.total, b.pattern)

    i.e. ``a.failure_rate >= b.failure_rate``; on a tie ``a.total >= b.total``; on a
    further tie ``a.pattern <= b.pattern``. Equivalently the report equals its own
    sort by ``key=lambda r: (-r.failure_rate, -r.total, r.pattern)``.

**Validates: Requirements 15.2** - the Patterns with at least one Problem_Record are
displayed ordered by failure rate descending, breaking ties by total record count
descending and any remaining ties by Pattern name ascending.

How the property is exercised
    * ``weakness_report`` is a **pure** function, so the property runs against it
      directly - no store, no mocks, no clock.
    * ``problem_records()`` draws ``pattern`` from a small fixed pool and
      ``most_recent_rating`` from all four ratings, so across a list of up to 40
      records the same Pattern recurs and Patterns frequently collide on both
      ``failure_rate`` and ``total``. That makes the count and name tie-breaks
      genuinely exercised by the property rather than only by the deterministic
      companions below.
    * The independent oracle recomputes each Pattern's ``total`` and
      ``failure_rate`` with ``round_half_up`` + ``Decimal`` (exactly as the
      implementation does) and asserts the report's membership equals the set of
      non-empty Patterns present, one row per Pattern.

Deterministic companions pin the exact behaviour the property describes
statistically:
    * :func:`test_orders_by_all_three_tie_break_levels` - one constructed input
      whose scrambled insertion order must be re-sorted across all three keys.
    * :func:`test_no_records_yields_empty_report` and
      :func:`test_only_empty_pattern_records_yields_empty_report` - the empty
      weakness-report indication (Req 15.3) and the empty-Pattern exclusion.

Implemented in Task 18.2 of the implementation plan.
_Requirements: 15.2_
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
)
from prep_tracker.domain.rounding import round_half_up
from prep_tracker.domain.status import derive_status
from prep_tracker.services.weakness_report import WeaknessRow, weakness_report
from tests.strategies import problem_records


# ---------------------------------------------------------------------------
# Optional Property (15.2)
# ---------------------------------------------------------------------------


# Feature: interview-prep-tracker, Optional Property (15.2): the weakness report is ordered by failure rate desc, then count desc, then name asc
@settings(max_examples=200, deadline=None)
@given(records=st.lists(problem_records(), max_size=40))
def test_weakness_report_is_ordered_by_failure_rate_then_count_then_name(
    records: list[ProblemRecord],
) -> None:
    """Validates: Requirements 15.2.

    The report is ordered by failure rate descending, then by total record count
    descending, then by Pattern name ascending; and (independent oracle) it
    contains exactly one row per non-empty Pattern with the correct ``total`` and
    ``failure_rate``.
    """
    result = weakness_report(records)

    # ORDERING (Req 15.2): the report equals its own sort by the composite key
    # (failure_rate desc, total desc, pattern asc). Negating the two integer keys
    # gives descending order while the name key stays ascending.
    assert result == sorted(
        result, key=lambda r: (-r.failure_rate, -r.total, r.pattern)
    )
    # PAIRWISE (more explicit): every adjacent pair is non-decreasing under that
    # composite key, so the priorities are applied in order.
    for a, b in zip(result, result[1:]):
        assert (-a.failure_rate, -a.total, a.pattern) <= (
            -b.failure_rate,
            -b.total,
            b.pattern,
        )

    # INDEPENDENT ORACLE: recompute the expected groups and values from scratch so
    # the test cannot pass on a list that is "sorted" but contains the wrong rows.
    nonempty = [record for record in records if record.pattern != ""]
    totals: dict[str, int] = defaultdict(int)
    again_counts: dict[str, int] = defaultdict(int)
    for record in nonempty:
        totals[record.pattern] += 1
        if record.most_recent_rating is RecallRating.Again:
            again_counts[record.pattern] += 1
    expected_rate = {
        pattern: round_half_up(
            Decimal(again_counts[pattern]) * Decimal(100) / Decimal(total)
        )
        for pattern, total in totals.items()
    }

    # MEMBERSHIP (Req 15.1/15.2): exactly the non-empty Patterns present, one row
    # each (no duplicates, none missing, no empty-Pattern row).
    assert {row.pattern for row in result} == set(totals)
    assert len(result) == len(totals)

    # VALUES: each row's total and failure rate match the oracle and stay in range.
    for row in result:
        assert row.total == totals[row.pattern]
        assert row.failure_rate == expected_rate[row.pattern]
        assert 0 <= row.failure_rate <= 100

    # EMPTY INDICATION (Req 15.3): no non-empty Pattern -> empty report.
    if not totals:
        assert result == []


# ---------------------------------------------------------------------------
# Deterministic companions
# ---------------------------------------------------------------------------


def _record(pattern: str, rating: RecallRating) -> ProblemRecord:
    """A minimal, valid ``ProblemRecord`` carrying just a Pattern and a rating.

    Only ``pattern`` and ``most_recent_rating`` affect the weakness report; every
    other field is fixed to a valid constant. ``status`` is kept consistent with
    the rating via :func:`derive_status` so the record is a faithful stored value.
    """
    return ProblemRecord(
        id=None,
        title="t",
        url="",
        difficulty=Difficulty.Easy,
        pattern=pattern,
        company="",
        notes="",
        time_taken_minutes=None,
        status=derive_status(rating),
        most_recent_rating=rating,
        ease_factor=Decimal("2.50"),
        interval_days=1,
        repetition_count=0,
        next_review_date=date(2024, 1, 1),
        created_date=date(2024, 1, 1),
        last_reviewed_at=None,
    )


def test_orders_by_all_three_tie_break_levels() -> None:
    """All three ordering keys are applied, in priority order (Req 15.2).

    The groups are built so each tie-break level decides at least one adjacency:

    * ``A`` (100%, total 2) before ``B`` (100%, total 1) - same rate, **count** desc.
    * ``C`` (50%, total 2) before ``D`` (50%, total 2)   - same rate & count, **name** asc.
    * rate descending overall: 100 (A, B) > 50 (C, D) > 0 (E).

    Records are inserted in scrambled order, so a correct result proves the report
    re-sorts rather than preserving input order.
    """
    records = [
        _record("E", RecallRating.Good),
        _record("C", RecallRating.Good),
        _record("A", RecallRating.Again),
        _record("D", RecallRating.Again),
        _record("B", RecallRating.Again),
        _record("C", RecallRating.Again),
        _record("E", RecallRating.Good),
        _record("A", RecallRating.Again),
        _record("D", RecallRating.Good),
    ]

    result = weakness_report(records)

    assert result == [
        WeaknessRow(pattern="A", failure_rate=100, total=2),
        WeaknessRow(pattern="B", failure_rate=100, total=1),
        WeaknessRow(pattern="C", failure_rate=50, total=2),
        WeaknessRow(pattern="D", failure_rate=50, total=2),
        WeaknessRow(pattern="E", failure_rate=0, total=2),
    ]


def test_no_records_yields_empty_report() -> None:
    """With no records there is no Pattern to rank -> empty report (Req 15.3)."""
    assert weakness_report([]) == []


def test_only_empty_pattern_records_yields_empty_report() -> None:
    """Empty-Pattern records belong to no group, so the report is empty (Req 15.3)."""
    records = [
        _record("", RecallRating.Again),
        _record("", RecallRating.Good),
    ]
    assert weakness_report(records) == []
