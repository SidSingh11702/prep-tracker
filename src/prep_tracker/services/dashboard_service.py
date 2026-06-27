"""Dashboard service.

Loads all records and activity dates from the Data_Store and assembles a single
``DashboardView`` -- pattern coverage, difficulty mix, weekly volume, study
streak and readiness -- by delegating to the pure ``domain/dashboard.py``
functions (Requirements 8-11).

This service is pure orchestration: no metric is computed here. Its only I/O is
``DataStore.load_all()`` (the record set), ``DataStore.activity_dates()`` (the
union of created dates and review-event dates) and
``DataStore.session_dates()`` (the dates of imported study sessions). The study
streak runs over ``activity_dates() | session_dates()`` so an imported session
-- including a zero-duration one -- makes its date count as active even when no
Problem_Record was logged or reviewed that day (Req 10.3, 18.2). Every number it
returns comes straight from a ``domain.dashboard`` function called on those
loaded values, so the assembled view can never diverge from the domain core's
own definitions.

Determinism by injection
------------------------
The service never reads the system clock. ``today`` (the current local date)
and ``tz`` (the user's local time zone) are supplied by the caller -- ``app.py``
resolves them once from the clock and passes them down -- and forwarded to the
clock-free domain functions. Given the same store contents and the same
``today``/``tz``, ``assemble`` always returns the same ``DashboardView``.

Placeholder created during project scaffolding (Task 1.1). Implemented in
Task 11.1 of the implementation plan; extended with the imported-session
streak union in Task 21.3.
_Requirements: 8.1, 9.1, 10.1, 10.3, 11.1, 18.2_
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, tzinfo

from prep_tracker.domain.dashboard import (
    DifficultyMix,
    PatternCoverage,
    Readiness,
    WeekCount,
    difficulty_mix,
    pattern_coverage,
    readiness,
    study_streak,
    weekly_volume,
)
from prep_tracker.persistence.store import DataStore

__all__ = [
    "DashboardView",
    "DashboardService",
]


@dataclass
class DashboardView:
    """The complete dashboard presented to the user (Requirements 8-11).

    This is the single value returned by :meth:`DashboardService.assemble`; the
    CLI renders each field without performing any further computation. Each
    attribute is the verbatim result of the corresponding pure
    ``domain.dashboard`` function called on the same loaded record set, so the
    view is a faithful aggregate of the domain core.

    Attributes:
        coverage: Per-Pattern counts, confidences and the weak Pattern from
            :func:`~prep_tracker.domain.dashboard.pattern_coverage` (Req 8);
            empty ``counts``/``confidences`` and a ``None`` weak Pattern signal
            the Req 8.7 empty state.
        difficulty: The Easy/Medium/Hard counts and normalized percentages from
            :func:`~prep_tracker.domain.dashboard.difficulty_mix` (Req 9);
            ``percentages`` is ``None`` when there are no records (Req 9.4).
        weekly_volume: Exactly eight Monday-anchored
            :class:`~prep_tracker.domain.dashboard.WeekCount` buckets -- the
            in-progress week plus the seven preceding weeks -- from
            :func:`~prep_tracker.domain.dashboard.weekly_volume` (Req 10.1).
        study_streak: The number of consecutive active days ending at and
            including ``today``, from
            :func:`~prep_tracker.domain.dashboard.study_streak` over the store's
            activity dates unioned with its imported-session dates (Req 10.3,
            10.4, 18.2); ``0`` when today is not active.
        readiness: The overall Readiness_Score and its "focus here next" callout
            from :func:`~prep_tracker.domain.dashboard.readiness` (Req 11);
            score ``0`` with an empty-state callout when there are no records
            (Req 11.9).
    """

    coverage: PatternCoverage
    difficulty: DifficultyMix
    weekly_volume: list[WeekCount]
    study_streak: int
    readiness: Readiness


class DashboardService:
    """Assembles the :class:`DashboardView` from the Data_Store (Req 8-11).

    Like the other services, this is a thin shell over the Data_Store and the
    pure domain core: it loads the records and activity dates once, then wires
    each metric through to the matching ``domain.dashboard`` function. No
    business logic lives here beyond that orchestration.
    """

    def __init__(self, store: DataStore) -> None:
        """Construct the dashboard service over a Data_Store.

        Args:
            store: The persistence adapter; :meth:`assemble` reads it via
                ``load_all()`` (the records), ``activity_dates()`` and
                ``session_dates()`` (whose union is the study-streak input,
                Req 10.3, 18.2).
        """
        self._store = store

    def assemble(self, today: date, tz: tzinfo | None = None) -> DashboardView:
        """Load the store and assemble the full :class:`DashboardView` (Req 8-11).

        Reads every Problem_Record via ``load_all()`` and the activity-date set
        via ``activity_dates()`` (created dates union review-event dates,
        Req 10.3) unioned with ``session_dates()`` (imported study-session
        dates, Req 18.2), then delegates to the pure ``domain.dashboard``
        functions:

        * ``coverage`` <- ``pattern_coverage(records)`` (Req 8.1)
        * ``difficulty`` <- ``difficulty_mix(records)`` (Req 9.1)
        * ``weekly_volume`` <- ``weekly_volume(records, today, tz)`` (Req 10.1)
        * ``study_streak`` <- ``study_streak(active_dates, today)`` where
          ``active_dates`` = ``activity_dates() | session_dates()`` so an
          imported session (including a zero-duration one) marks its date active
          (Req 10.3, 18.2)
        * ``readiness`` <- ``readiness(records, today, tz)`` (Req 11.1)

        No metric is computed here -- this is pure delegation. ``today`` and
        ``tz`` are injected by the caller and forwarded to the windowing/clock
        functions so the service itself never reads the clock.

        Args:
            today: The current local date, used for the weekly-volume window,
                the study streak and the readiness volume component.
            tz: The user's local time zone, forwarded to the date-windowing
                functions. ``None`` leaves the domain functions' default
                behavior unchanged.

        Returns:
            A :class:`DashboardView` aggregating all five metrics for ``today``.
        """
        records = self._store.load_all()
        active_dates = self._store.activity_dates() | self._store.session_dates()

        return DashboardView(
            coverage=pattern_coverage(records),
            difficulty=difficulty_mix(records),
            weekly_volume=weekly_volume(records, today, tz),
            study_streak=study_streak(active_dates, today),
            readiness=readiness(records, today, tz),
        )
