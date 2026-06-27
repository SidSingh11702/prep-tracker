"""Property test for queue ordering (Property 13).

This module isolates **Property 13** from the design's correctness properties so
a failure here points squarely at the ordering of
:meth:`~prep_tracker.services.review_queue.ReviewQueue.due_today` rather than at
the due-set membership/count (Property 12, its own module) or any domain
computation.

Property 13 - *The due set is ordered by next review date then title*
    For any set of stored ``ProblemRecord`` and any ``today``, the due list is
    sorted primarily by ``next_review_date`` ascending and, within an equal
    date, by ``title`` ascending. Equivalently, for every adjacent pair
    ``(a, b)`` in the due list ``(a.next_review_date, a.title) <=
    (b.next_review_date, b.title)``.

**Validates: Requirements 4.3** - the Review_Queue orders Due_Problems primarily
by Next_Review_Date ascending and secondarily, for Due_Problems sharing a
Next_Review_Date, by title ascending.

How the property is exercised
    * The property is checked against the **service layer with a real, fresh
      temporary** :class:`~prep_tracker.persistence.store.DataStore` per example
      (no mocks), so it exercises the genuine ``load_all`` -> filter -> sort path.
    * A *fresh* SQLite database is created **inside the test body** for every
      example (``tempfile.TemporaryDirectory``) rather than via a pytest
      fixture, which isolates examples and avoids the
      ``HealthCheck.function_scoped_fixture`` warning. The per-example deadline
      is disabled because the work is real disk I/O whose timing this property
      does not assert.
    * ``problem_records()`` draws ``next_review_date`` from ``dates()``, which
      seeds week-boundary values (Mondays/Sundays); across a list this makes
      same-date collisions frequent, so the secondary title tie-break is
      genuinely exercised by the property and not only by the deterministic
      tests below.

Two deterministic companions pin the secondary tie-break unambiguously and
document the exact string ordering the implementation relies on:
    * :func:`test_same_date_records_come_back_title_sorted` - records sharing a
      ``next_review_date`` come back ordered by title ascending.
    * :func:`test_title_tie_break_uses_default_string_ordering` - the tie-break
      uses Python's default string comparison (codepoint order), so uppercase
      letters sort before lowercase, matching the implementation's
      ``key=...title`` exactly.

Implemented in Task 9.3 of the implementation plan.
"""

from __future__ import annotations

import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Status,
)
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.review_queue import ReviewQueue
from tests.strategies import dates, problem_records


# ---------------------------------------------------------------------------
# Property 13
# ---------------------------------------------------------------------------


@settings(max_examples=200, deadline=None)
@given(records=st.lists(problem_records(), max_size=30), today=dates())
def test_due_queue_is_ordered_by_next_review_date_then_title(
    records: list[ProblemRecord], today: date
) -> None:
    # Feature: interview-prep-tracker, Property 13: The due set is ordered by next review date then title
    """Validates: Requirements 4.3.

    The due list is ordered primarily by ``next_review_date`` ascending and,
    within an equal date, by ``title`` ascending.
    """
    # A fresh database per example keeps examples isolated and avoids the
    # function-scoped-fixture health check (see the module docstring).
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "ordering.db")
        for record in records:
            store.insert(record)
        view = ReviewQueue(store).due_today(today)

    due = view.due

    # ORDERING (Req 4.3): the due list equals its own sort by
    # (next_review_date, title). Python's sort is stable, so this equality holds
    # exactly when the list is already ordered by that key.
    assert due == sorted(due, key=lambda r: (r.next_review_date, r.title))

    # PAIRWISE (more explicit): every adjacent pair is non-decreasing under the
    # (next_review_date, title) ordering -- primary by date, secondary by title.
    for a, b in zip(due, due[1:]):
        assert (a.next_review_date, a.title) <= (b.next_review_date, b.title)


# ---------------------------------------------------------------------------
# Deterministic companions: pin the secondary (title) tie-break explicitly
# ---------------------------------------------------------------------------


def _due_record(title: str, review_date: date) -> ProblemRecord:
    """A minimal, valid, already-due ``ProblemRecord`` with the given title/date.

    All non-ordering fields are fixed to valid constants so the only thing that
    varies between records in the deterministic tests is the ``title`` (and the
    shared ``next_review_date``), making the title tie-break the sole driver of
    the resulting order.
    """
    return ProblemRecord(
        id=None,
        title=title,
        url="",
        difficulty=Difficulty.Easy,
        pattern="",
        company="",
        notes="",
        time_taken_minutes=None,
        status=Status.Solved,
        most_recent_rating=RecallRating.Good,
        ease_factor=Decimal("2.50"),
        interval_days=1,
        repetition_count=0,
        next_review_date=review_date,
        created_date=review_date,
        last_reviewed_at=None,
    )


def test_same_date_records_come_back_title_sorted() -> None:
    """Records sharing a ``next_review_date`` come back ordered by title (Req 4.3).

    Three records inserted out of title order ("banana", "apple", "cherry") on
    one shared due date must be returned title-ascending, proving the secondary
    tie-break is applied rather than insertion order being preserved.
    """
    review_date = date(2024, 6, 1)
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "ordering_tie_break.db")
        for title in ("banana", "apple", "cherry"):
            store.insert(_due_record(title, review_date))
        view = ReviewQueue(store).due_today(review_date)

    assert [record.title for record in view.due] == ["apple", "banana", "cherry"]


def test_title_tie_break_uses_default_string_ordering() -> None:
    """The title tie-break uses Python's default string comparison (Req 4.3).

    Default ``str`` ordering is by code point, so uppercase letters (e.g. 'A' =
    65, 'C' = 67) sort before lowercase ones ('a' = 97, 'b' = 98). This matches
    the implementation's ``key=lambda r: (r.next_review_date, r.title)`` exactly.
    """
    review_date = date(2024, 6, 1)
    titles = ["banana", "Apple", "Cherry", "apple"]
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "ordering_case.db")
        for title in titles:
            store.insert(_due_record(title, review_date))
        view = ReviewQueue(store).due_today(review_date)

    ordered_titles = [record.title for record in view.due]
    # Equal to Python's own sort of the same titles ...
    assert ordered_titles == sorted(titles)
    # ... and, made explicit, uppercase precedes lowercase by code point.
    assert ordered_titles == ["Apple", "Cherry", "apple", "banana"]
