"""Weakness report service (optional capability, Requirement 15).

Ranks Patterns by how often their problems are *failed* so the candidate can
target their weakest areas first. For each Pattern the report carries a failure
rate -- the share of that Pattern's Problem_Records whose most recent
Recall_Rating is ``Again``, expressed as a whole number 0-100 (Req 15.1) -- and
the Patterns are ordered by failure rate descending, then by total record count
descending, then by Pattern name ascending (Req 15.2).

Like the company view, this is a read-only reporting view built from the same
``ProblemRecord`` set as the rest of the dashboard; it adds a reporting function,
not schema. Following the project's "functional core, imperative shell" split it
ships in two pieces:

* :func:`weakness_report` -- a **pure** function over a list of records (no I/O,
  no clock, no database) that does all the counting, rate computation and
  ordering. This is the unit-/property-testable core (the ordering property is
  Task 18.2).
* :class:`WeaknessReportService` -- a **thin** shell whose only I/O is
  ``DataStore.load_all()``; it loads the records and delegates to the pure
  function. The CLI verb (Task 18.3) renders the rows it returns.

Empty-Pattern handling (a deliberate choice)
-------------------------------------------
Requirement 15.1 ranks "each Pattern that has at least one associated
Problem_Record". A Problem_Record whose ``pattern`` is the empty string has *no*
Pattern, so it does not belong to any Pattern group. This report therefore
**excludes empty-Pattern records entirely**, matching the dashboard's
pattern-coverage rule (Req 8.6) so the two views agree on what a "Pattern" is.

Empty-report indication (Req 15.3)
---------------------------------
The report is the empty list exactly when there is no Pattern to rank -- that is,
when no record has a non-empty Pattern. This covers both the literal "no
Problem_Record exists" case and the case where every record's Pattern is empty.
The empty list *is* the empty weakness-report indication; the human-facing "no
data yet" message is a presentation concern handled by the CLI (Task 18.3).

Implemented in Task 18.1 of the implementation plan.
_Requirements: 15.1, 15.2, 15.3_
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from prep_tracker.domain.models import ProblemRecord, RecallRating
from prep_tracker.domain.rounding import round_half_up
from prep_tracker.persistence.store import DataStore

__all__ = [
    "WeaknessRow",
    "weakness_report",
    "WeaknessReportService",
]


@dataclass(frozen=True)
class WeaknessRow:
    """One ranked Pattern in the weakness report (Req 15).

    Frozen because a reported row is an immutable value: the report is produced
    once, ordered, and rendered without mutation.

    Attributes:
        pattern: The (non-empty) Pattern name this row ranks.
        failure_rate: The Pattern's failure rate as a whole number in
            ``[0, 100]`` (Req 15.1): the count of the Pattern's records whose
            most recent Recall_Rating is ``Again`` divided by the Pattern's
            total record count, multiplied by 100 and rounded half-up. It is the
            primary ordering key (descending, Req 15.2).
        total: The total count of the Pattern's Problem_Records (Req 15.1) -- the
            denominator of ``failure_rate`` and the first tie-break key
            (descending, Req 15.2).
    """

    pattern: str
    failure_rate: int
    total: int


def weakness_report(records: list[ProblemRecord]) -> list[WeaknessRow]:
    """Rank non-empty Patterns by failure rate (Req 15.1-15.3).

    For every Pattern that has at least one record (records whose Pattern is the
    empty string are excluded -- see the module docstring), this computes a
    :class:`WeaknessRow` whose ``failure_rate`` is
    ``round_half_up(again_count / total * 100)`` (Req 15.1) and orders the rows
    by failure rate descending, then by total record count descending, then by
    Pattern name ascending (Req 15.2).

    The rate is computed with ``Decimal`` so the half-up rounding of an exact
    ``.5`` is correct rather than subject to binary-float error, consistent with
    every other rounded metric in the system. Because ``again_count`` never
    exceeds ``total``, the rate is always within ``[0, 100]``.

    Args:
        records: The Problem_Records to rank. May be empty.

    Returns:
        The ranked rows, ordered per Req 15.2. The empty list when no record has
        a non-empty Pattern -- the empty weakness-report indication (Req 15.3).
    """
    totals: dict[str, int] = defaultdict(int)
    again_counts: dict[str, int] = defaultdict(int)
    for record in records:
        if record.pattern == "":
            continue  # a record with no Pattern belongs to no group (Req 15.1)
        totals[record.pattern] += 1
        if record.most_recent_rating is RecallRating.Again:
            again_counts[record.pattern] += 1

    rows = [
        WeaknessRow(
            pattern=pattern,
            # failure rate as a whole 0-100 (Req 15.1); Decimal keeps half-up exact.
            failure_rate=round_half_up(
                Decimal(again_counts[pattern]) * Decimal(100) / Decimal(total)
            ),
            total=total,
        )
        for pattern, total in totals.items()
    ]

    # Order by failure rate desc, then total desc, then name asc (Req 15.2).
    # Negating the two integer keys yields descending order while the string key
    # stays ascending; comparing a single tuple applies the priorities in order.
    return sorted(rows, key=lambda row: (-row.failure_rate, -row.total, row.pattern))


class WeaknessReportService:
    """Builds the weakness report from the Data_Store (Req 15).

    A thin shell over the Data_Store and the pure :func:`weakness_report`: its
    only I/O is ``DataStore.load_all()``; all counting, rate computation and
    ordering live in the pure function. No business logic lives here beyond that
    orchestration.
    """

    def __init__(self, store: DataStore) -> None:
        """Construct the service over a Data_Store.

        Args:
            store: The persistence adapter; :meth:`report` reads it via
                ``load_all()``.
        """
        self._store = store

    def report(self) -> list[WeaknessRow]:
        """Load all records and return the ranked weakness report (Req 15.1-15.3).

        Returns:
            The rows ordered per Req 15.2, or the empty list when there is no
            Pattern to rank (the empty weakness-report indication, Req 15.3).
        """
        return weakness_report(self._store.load_all())
