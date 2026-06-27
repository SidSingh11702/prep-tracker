"""Company-specific view (optional capability, Requirement 14).

Given a target company, this module selects the Problem_Records whose company
tag matches that company *without regard to letter case* (Req 14.1) and reports
the count of those matching records grouped by Pattern (Req 14.2). When no
record matches, the view is flagged empty so the caller can render an
empty-result indication (Req 14.3).

Functional core, thin shell
---------------------------
Following the same split as the rest of the service layer, the matching and
grouping logic is a pure function -- :func:`company_view` -- over an in-memory
list of records, while :class:`CompanyViewService` is a thin wrapper whose only
I/O is ``DataStore.load_all()``. The pure function is trivial to unit-test
without a database, and the service simply loads the records and delegates to
it, so the two can never diverge.

Case-insensitive matching
--------------------------
Matching uses ``str.casefold`` on both sides
(``record.company.casefold() == company.casefold()``), the same comparison the
:class:`~prep_tracker.services.tracker.Tracker` company filter uses (Req 6.4),
so the two read the company tag identically. ``casefold`` (rather than
``lower``) is used for robust Unicode-aware case folding.

Empty-Pattern handling (design decision)
----------------------------------------
Requirement 14.2 says to group the matching records "by Pattern" and, unlike the
Pattern-coverage dashboard (Req 8.6), states no exclusion of records whose
Pattern is empty. This module therefore groups **every** matching record by its
Pattern value as stored, including the empty string ``""`` as its own group when
matching records carry an empty Pattern. That keeps ``sum(pattern_counts.values())``
equal to ``len(records)`` so the per-Pattern breakdown accounts for every
matching record. (If empty-Pattern records should instead be excluded here, that
is a one-line change confined to this function.)

Ordering
--------
``records`` preserves the order produced by ``DataStore.load_all()`` (ascending
``id``), so the view lists problems in the same stable order as the rest of the
app. ``pattern_counts`` is ordered by ascending Pattern name for deterministic,
stable display, mirroring
:func:`~prep_tracker.domain.dashboard.pattern_coverage`.

Empty-result indication
-----------------------
When no record's company matches, ``records`` is an empty list, ``pattern_counts``
is an empty dict and ``is_empty`` is ``True`` (Req 14.3). That ``is_empty`` flag
*is* the empty-result indication; the human-facing "no problems for <company>"
message is a presentation concern handled by the CLI (Task 17.3).

Implemented in Task 17.1 of the implementation plan.
_Requirements: 14.1, 14.2, 14.3_
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from prep_tracker.domain.models import ProblemRecord
from prep_tracker.persistence.store import DataStore

__all__ = [
    "CompanyView",
    "company_view",
    "CompanyViewService",
]


@dataclass
class CompanyView:
    """The company-specific view of progress for one target company (Req 14).

    Attributes:
        company: The target company exactly as requested by the caller (the
            original casing is preserved for display; matching itself ignores
            case). This is the company the view was built for, not necessarily
            the casing stored on any record.
        records: The Problem_Records whose company tag matches ``company``
            case-insensitively (Req 14.1), in ``DataStore.load_all()`` order
            (ascending ``id``). Empty when nothing matches (Req 14.3).
        pattern_counts: The count of the matching ``records`` grouped by their
            Pattern (Req 14.2), keyed by the exact Pattern string and ordered by
            ascending Pattern name. Includes the empty-string Pattern ``""`` as
            its own group when matching records carry an empty Pattern, so the
            counts sum to ``len(records)``. Empty when nothing matches.
        is_empty: ``True`` when no record matched the company -- the
            empty-result indication of Req 14.3. Equivalent to ``not records``;
            stored explicitly so the caller can branch on it directly.
    """

    company: str
    records: list[ProblemRecord]
    pattern_counts: dict[str, int]
    is_empty: bool


def company_view(records: list[ProblemRecord], company: str) -> CompanyView:
    """Build the :class:`CompanyView` for ``company`` over ``records`` (Req 14.1-14.3).

    Pure and deterministic: it reads no clock and performs no I/O. The records
    whose company tag equals ``company`` under case-insensitive comparison
    (``casefold`` on both sides) are selected in their original order (Req 14.1)
    and grouped into per-Pattern counts (Req 14.2). When none match, the
    returned view has empty ``records`` and ``pattern_counts`` and
    ``is_empty`` set to ``True`` (Req 14.3).

    Args:
        records: The full set of Problem_Records to view, typically from
            ``DataStore.load_all()`` (ascending ``id`` order, which is
            preserved in the result).
        company: The target company to match; compared case-insensitively and
            echoed back unchanged on the returned :class:`CompanyView`.

    Returns:
        A :class:`CompanyView` holding the matching records, their per-Pattern
        counts and the ``is_empty`` empty-result flag.
    """
    target = company.casefold()
    matching = [
        record for record in records if record.company.casefold() == target
    ]

    # Group the matching records by their Pattern value as stored (Req 14.2).
    # Empty-string Patterns form their own group; see the module docstring for
    # the rationale (Req 14.2 states no empty-Pattern exclusion, unlike Req 8.6).
    grouped: defaultdict[str, int] = defaultdict(int)
    for record in matching:
        grouped[record.pattern] += 1
    # Order by ascending Pattern name for deterministic, stable display.
    pattern_counts = {pattern: grouped[pattern] for pattern in sorted(grouped)}

    return CompanyView(
        company=company,
        records=matching,
        pattern_counts=pattern_counts,
        is_empty=not matching,
    )


class CompanyViewService:
    """Builds a :class:`CompanyView` from the Data_Store (Req 14).

    A thin shell over the Data_Store and the pure :func:`company_view`: its only
    I/O is ``DataStore.load_all()``. It loads every Problem_Record once and
    delegates the matching and grouping to the pure function, so no business
    logic lives here.
    """

    def __init__(self, store: DataStore) -> None:
        """Construct the service over a Data_Store.

        Args:
            store: The persistence adapter; :meth:`view` reads it via
                ``load_all()``.
        """
        self._store = store

    def view(self, company: str) -> CompanyView:
        """Load all records and return the :class:`CompanyView` for ``company``.

        Reads every Problem_Record via ``DataStore.load_all()`` and delegates to
        :func:`company_view`, which performs the case-insensitive company match
        (Req 14.1), the per-Pattern grouping (Req 14.2) and the empty-result
        flagging (Req 14.3).

        Args:
            company: The target company to view; matched case-insensitively.

        Returns:
            The :class:`CompanyView` for ``company`` over the stored records.
        """
        records = self._store.load_all()
        return company_view(records, company)
