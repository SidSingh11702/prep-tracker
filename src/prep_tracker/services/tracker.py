"""Tracker service: list and filter.

Lists Problem_Records and applies the pattern/company (case-insensitive) and
difficulty/status (exact) filters, combined as an AND of active filters, with an
empty-result indication (Requirement 6).

The service is a thin shell over the Data_Store: its only I/O is
``DataStore.load_all()``. Filtering is a pure, in-memory operation over the
loaded records, which trivially meets the "within 1 second" responsiveness
requirement (Req 6.8) for a single-user local dataset.

Active vs. inactive filters
---------------------------
A field of :class:`Filters` left as ``None`` means that filter is *not active*.
A filter set to any concrete value -- including the empty string ``""`` -- is
active. An active empty-string pattern/company filter therefore matches records
whose pattern/company is itself empty, which keeps the case-insensitive
comparison rule uniform (``"".casefold() == "".casefold()``).

Empty-result indication
-----------------------
When at least one filter is active and no record matches, ``list`` returns an
empty list. That empty list *is* the empty-result indication (Req 6.7); the
human-facing "no results" message is a presentation concern handled by the CLI.

Placeholder created during project scaffolding (Task 1.1). Implemented in
Task 10.1 of the implementation plan.
_Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7_
"""

from __future__ import annotations

from dataclasses import dataclass

from prep_tracker.domain.models import Difficulty, ProblemRecord, Status
from prep_tracker.persistence.store import DataStore

__all__ = [
    "Filters",
    "Tracker",
]


@dataclass
class Filters:
    """The set of list filters; a ``None`` field means that filter is inactive.

    ``pattern`` and ``company`` are matched case-insensitively (Req 6.2, 6.4);
    ``difficulty`` and ``status`` are matched exactly (Req 6.3, 6.5). When every
    field is ``None`` no filter is active and the full list is returned (Req
    6.1).
    """

    pattern: str | None = None
    difficulty: Difficulty | None = None
    company: str | None = None
    status: Status | None = None


class Tracker:
    """Lists and filters Problem_Records loaded from the Data_Store (Req 6)."""

    def __init__(self, store: DataStore) -> None:
        self._store = store

    def list(self, filters: Filters) -> list[ProblemRecord]:
        """Return the records satisfying every active filter (Requirement 6).

        With no active filter the full record set is returned (Req 6.1). Pattern
        and company are compared case-insensitively via ``casefold`` (Req 6.2,
        6.4); difficulty and status are compared exactly (Req 6.3, 6.5).
        Multiple active filters combine as a logical AND -- a record is included
        only when it satisfies every active filter (Req 6.6). When at least one
        filter is active and nothing matches, the returned list is empty and
        signals the empty-result indication (Req 6.7).
        """

        records = self._store.load_all()
        return [record for record in records if self._matches(record, filters)]

    @staticmethod
    def _matches(record: ProblemRecord, filters: Filters) -> bool:
        """Return whether ``record`` satisfies every active filter.

        Each ``None`` filter is skipped, so when all filters are inactive this
        returns ``True`` for every record (the Req 6.1 "return all" behavior).
        Active filters combine as AND: the first unsatisfied active filter
        short-circuits to ``False`` (Req 6.6).
        """

        if filters.pattern is not None and (
            record.pattern.casefold() != filters.pattern.casefold()
        ):
            return False
        if filters.company is not None and (
            record.company.casefold() != filters.company.casefold()
        ):
            return False
        if filters.difficulty is not None and record.difficulty != filters.difficulty:
            return False
        if filters.status is not None and record.status != filters.status:
            return False
        return True
