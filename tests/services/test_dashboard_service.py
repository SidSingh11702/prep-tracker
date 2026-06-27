"""Unit / integration test for Dashboard service assembly (Task 11.2).

This is an example-based integration test (not a property test). It drives the
real :class:`~prep_tracker.services.dashboard_service.DashboardService` against a
real, temporary :class:`~prep_tracker.persistence.store.DataStore` on disk (via
pytest's function-scoped ``tmp_path``) and confirms the one thing this service is
responsible for: **pure orchestration**. The service must load the records and
activity dates once and wire each dashboard metric *through* to the matching
pure ``domain.dashboard`` function -- performing no computation of its own.

The core assertions therefore compare each assembled field to the pure function
called directly on the *same* store-loaded inputs:

* ``view.coverage``       == ``pattern_coverage(records)``        (Req 8.1)
* ``view.difficulty``     == ``difficulty_mix(records)``          (Req 9.1)
* ``view.weekly_volume``  == ``weekly_volume(records, today)``    (Req 10.1)
* ``view.study_streak``   == ``study_streak(active_dates, today)``(Req 10.3)
* ``view.readiness``      == ``readiness(records, today)``        (Req 11.1)

where ``records = store.load_all()`` and ``active_dates = store.activity_dates()``
are loaded exactly the way the service loads them. ``PatternCoverage``,
``DifficultyMix``, ``WeekCount`` and ``Readiness`` are dataclasses, so ``==``
compares by value -- an equal value proves the field is the verbatim result of
the pure function on the same input, i.e. the service added nothing.

Because those equalities alone could pass even for a trivial implementation,
the test also pins a set of **concrete, independently-computed** facts about the
seeded data (exact pattern counts with the empty-Pattern record excluded, the
eight Monday-anchored volume buckets, the activity-date set, a bounded readiness
score and a known study streak) so the assembly is checked against reality, not
just against itself.

_Requirements: 8.1, 9.1, 10.1, 11.1_
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from prep_tracker.domain.dashboard import (
    difficulty_mix,
    pattern_coverage,
    readiness,
    study_streak,
    weekly_volume,
)
from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Status,
)
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.dashboard_service import DashboardService

# A fixed "today" keeps every windowed metric (weekly volume, streak, readiness
# volume component) deterministic. 2024-03-15 is a Friday, so the Monday of its
# in-progress week is 2024-03-11; the trailing-8-week window therefore spans the
# Mondays 2024-01-22 .. 2024-03-11 inclusive.
TODAY = date(2024, 3, 15)

# Status is always derived from the most recent rating (Req 1.9); this local map
# keeps each seeded record internally consistent without importing the domain
# helper, so the records look exactly like ones the logger would have produced.
_STATUS_BY_RATING: dict[RecallRating, Status] = {
    RecallRating.Again: Status.Failed,
    RecallRating.Hard: Status.Needs_Work,
    RecallRating.Good: Status.Solved,
    RecallRating.Easy: Status.Solved,
}


def make_record(
    *,
    title: str,
    pattern: str,
    difficulty: Difficulty,
    rating: RecallRating,
    created_date: date,
    next_review_date: date,
    ease_factor: Decimal = Decimal("2.50"),
    interval_days: int = 7,
    repetition_count: int = 1,
    url: str = "",
    company: str = "",
    notes: str = "",
    time_taken_minutes: int | None = None,
    last_reviewed_at: datetime | None = None,
) -> ProblemRecord:
    """Build a valid, unpersisted ``ProblemRecord`` (``id=None``) for seeding.

    ``status`` is derived from ``rating`` so the record is self-consistent;
    callers vary only the fields the dashboard metrics actually read (pattern,
    difficulty, most-recent rating, created/next-review dates).
    """
    return ProblemRecord(
        id=None,
        title=title,
        url=url,
        difficulty=difficulty,
        pattern=pattern,
        company=company,
        notes=notes,
        time_taken_minutes=time_taken_minutes,
        status=_STATUS_BY_RATING[rating],
        most_recent_rating=rating,
        ease_factor=ease_factor,
        interval_days=interval_days,
        repetition_count=repetition_count,
        next_review_date=next_review_date,
        created_date=created_date,
        last_reviewed_at=last_reviewed_at,
    )


# The seeded record set: small but varied -- four non-empty patterns (Arrays
# appears twice with differing ratings so its confidence is a non-trivial mean),
# one empty-Pattern record that must be excluded from coverage (Req 8.6), an
# even Easy/Medium/Hard difficulty split, and created dates spread across the
# trailing-8-week window including one on TODAY itself (so the streak is >= 1).
def _seed_records() -> list[ProblemRecord]:
    return [
        make_record(  # created on TODAY -> guarantees today is an active day
            title="Two Sum",
            pattern="Arrays",
            difficulty=Difficulty.Easy,
            rating=RecallRating.Good,  # confidence 67
            created_date=date(2024, 3, 15),
            next_review_date=date(2024, 3, 22),
        ),
        make_record(
            title="Add Two Numbers",
            pattern="Linked List",
            difficulty=Difficulty.Medium,
            rating=RecallRating.Hard,  # confidence 33
            created_date=date(2024, 3, 11),
            next_review_date=date(2024, 3, 14),
        ),
        make_record(
            title="Longest Substring",
            pattern="Sliding Window",
            difficulty=Difficulty.Medium,
            rating=RecallRating.Easy,  # confidence 100
            created_date=date(2024, 3, 4),
            next_review_date=date(2024, 3, 18),
        ),
        make_record(
            title="Median of Two Sorted Arrays",
            pattern="Arrays",
            difficulty=Difficulty.Hard,
            rating=RecallRating.Again,  # confidence 0 -> Arrays mean = (67+0)/2 = 34
            created_date=date(2024, 2, 26),
            next_review_date=date(2024, 2, 27),
        ),
        make_record(  # empty Pattern -> excluded from coverage everywhere (Req 8.6)
            title="Reverse Integer",
            pattern="",
            difficulty=Difficulty.Easy,
            rating=RecallRating.Good,
            created_date=date(2024, 2, 19),
            next_review_date=date(2024, 3, 1),
        ),
        make_record(
            title="Zigzag Conversion",
            pattern="Strings",
            difficulty=Difficulty.Hard,
            rating=RecallRating.Good,  # confidence 67
            created_date=date(2024, 1, 22),
            next_review_date=date(2024, 2, 1),
        ),
    ]


def test_assemble_wires_each_metric_through_to_the_pure_functions(
    tmp_path: Path,
) -> None:
    """The assembled view equals each pure metric computed on the same inputs.

    Validates Requirements 8.1, 9.1, 10.1 and 11.1: the dashboard service is
    pure orchestration -- every field of the ``DashboardView`` is the verbatim
    result of a ``domain.dashboard`` function called on the records / activity
    dates loaded from the store.
    """
    store = DataStore(tmp_path / "prep.db")

    # Seed the varied record set, capturing the store-assigned ids so review
    # events (which the streak depends on) can reference real problems.
    persisted = [store.insert(record) for record in _seed_records()]
    two_sum_id = persisted[0].id
    add_two_numbers_id = persisted[1].id
    assert two_sum_id is not None and add_two_numbers_id is not None

    # Two review events on days adjacent to TODAY so activity_dates() carries
    # both created dates and review dates, and the streak runs back several days.
    store.append_review_event(
        two_sum_id, datetime(2024, 3, 14, 9, 30), RecallRating.Good
    )
    store.append_review_event(
        add_two_numbers_id, datetime(2024, 3, 13, 18, 0), RecallRating.Good
    )

    # Load the canonical inputs exactly the way DashboardService.assemble does.
    records = store.load_all()
    active_dates = store.activity_dates()

    view = DashboardService(store).assemble(TODAY)

    # --- Core wiring: each field == the pure function on the same input -------
    # Dataclasses compare by value, so equality proves the service delegated
    # without altering the result (and tz defaults to None on both sides).
    assert view.coverage == pattern_coverage(records)  # Req 8.1
    assert view.difficulty == difficulty_mix(records)  # Req 9.1
    assert view.weekly_volume == weekly_volume(records, TODAY)  # Req 10.1
    assert view.study_streak == study_streak(active_dates, TODAY)  # Req 10.3
    assert view.readiness == readiness(records, TODAY)  # Req 11.1

    # --- Concrete sanity checks (independent of the service) ------------------
    # Pattern coverage: counts reflect the four non-empty patterns, and the
    # empty-Pattern "Reverse Integer" record is excluded (Req 8.6).
    assert view.coverage.counts == {
        "Arrays": 2,
        "Linked List": 1,
        "Sliding Window": 1,
        "Strings": 1,
    }
    assert "" not in view.coverage.counts
    assert sum(view.coverage.counts.values()) == 5  # 6 records, 1 excluded
    # Arrays mean of Good(67) and Again(0) is 33.5 -> half-up 34.
    assert view.coverage.confidences["Arrays"] == 34
    # Weak pattern is the lowest-confidence one (Linked List, 33).
    assert view.coverage.weak_pattern == "Linked List"

    # Difficulty mix: even 2/2/2 split; percentages exist and sum to exactly 100
    # (Req 9.2, 9.3). The +1 rounding remainder goes to Hard (tie-break order).
    assert view.difficulty.counts == {
        Difficulty.Easy: 2,
        Difficulty.Medium: 2,
        Difficulty.Hard: 2,
    }
    assert view.difficulty.percentages is not None
    assert sum(view.difficulty.percentages.values()) == 100

    # Weekly volume: exactly 8 Monday-anchored buckets, oldest first, with the
    # records bucketed by their created week (Req 10.1).
    assert len(view.weekly_volume) == 8
    assert [(wc.week_start, wc.count) for wc in view.weekly_volume] == [
        (date(2024, 1, 22), 1),
        (date(2024, 1, 29), 0),
        (date(2024, 2, 5), 0),
        (date(2024, 2, 12), 0),
        (date(2024, 2, 19), 1),
        (date(2024, 2, 26), 1),
        (date(2024, 3, 4), 1),
        (date(2024, 3, 11), 2),
    ]

    # Activity dates: the union of created dates and the two review dates
    # (independent oracle for the streak input).
    assert active_dates == {
        date(2024, 1, 22),
        date(2024, 2, 19),
        date(2024, 2, 26),
        date(2024, 3, 4),
        date(2024, 3, 11),
        date(2024, 3, 13),  # review event
        date(2024, 3, 14),  # review event
        date(2024, 3, 15),  # created on TODAY
    }
    # Streak walks back 03-15, 03-14, 03-13 (all active), stops at 03-12.
    assert view.study_streak >= 1  # today is active (a record was created today)
    assert view.study_streak == 3

    # Readiness score is always a whole number in [0, 100] (Req 11.1).
    assert 0 <= view.readiness.score <= 100


def test_assemble_on_empty_store_matches_pure_empty_states(tmp_path: Path) -> None:
    """With no records, every field equals the pure function's empty state.

    Confirms the orchestration holds at the boundary too: empty coverage,
    no difficulty percentages (Req 9.4), eight zero-count weeks, a zero streak,
    and a readiness score of 0 (Req 11.9) -- all sourced from the pure functions.
    """
    store = DataStore(tmp_path / "prep.db")

    records = store.load_all()
    active_dates = store.activity_dates()
    assert records == [] and active_dates == set()

    view = DashboardService(store).assemble(TODAY)

    # Same through-wiring as the populated case, evaluated on empty inputs.
    assert view.coverage == pattern_coverage(records)
    assert view.difficulty == difficulty_mix(records)
    assert view.weekly_volume == weekly_volume(records, TODAY)
    assert view.study_streak == study_streak(active_dates, TODAY)
    assert view.readiness == readiness(records, TODAY)

    # Concrete empty-state facts.
    assert view.coverage.counts == {}
    assert view.coverage.weak_pattern is None
    assert view.difficulty.percentages is None  # Req 9.4
    assert len(view.weekly_volume) == 8
    assert all(wc.count == 0 for wc in view.weekly_volume)
    assert view.study_streak == 0
    assert view.readiness.score == 0  # Req 11.9
