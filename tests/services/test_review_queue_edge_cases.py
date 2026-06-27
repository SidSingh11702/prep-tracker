"""Unit tests for Review_Queue edge cases (Task 9.7).

These are example-based unit tests that pin the three edge behaviours the
Review_Queue property tests intentionally don't cover for
:class:`~prep_tracker.services.review_queue.ReviewQueue`
(``services/review_queue.py``):

* **An invalid rating is rejected and the record is left unchanged (Req 5.6).**
  ``review`` is typed to take a :class:`~prep_tracker.domain.models.RecallRating`,
  but the CLI may pass arbitrary input, so the rating is checked defensively at
  the boundary. A non-``RecallRating`` value (a plain string, an int, ``None``)
  is rejected with ``Result.err(list[ValidationError])`` -- the same
  field-level shape ``ProblemLogger.create`` produces for Req 1.5 -- whose error
  identifies the offending ``"rating"`` field, and **nothing is written**: the
  stored record equals the inserted record exactly.
* **A review of a record that is not currently due is rejected and the record
  is left unchanged (Req 5.7).** When the record's ``next_review_date`` is after
  today, ``review`` returns ``Result.err(NotDueError(...))`` naming that id and
  leaves the stored record untouched.
* **The empty-queue indication (Req 4.5).** ``due_today`` reports ``is_empty``
  exactly when no record is due -- both for a genuinely empty store and for a
  store holding only future-dated records -- and reports ``is_empty`` ``False``
  once a due record exists, so the flag is meaningful.

Each test builds a real :class:`~prep_tracker.persistence.store.DataStore` over a
fresh per-test SQLite file (pytest's function-scoped ``tmp_path``) plus a
:class:`ReviewQueue`, so the rejections and the empty-queue flag are exercised
through the genuine load/validate/persist path -- no mocks. A contrast test on
each axis (a valid review of a due record succeeds; a due record makes the queue
non-empty) establishes that the rejections are real differences in behaviour
rather than a method that never succeeds.

_Requirements: 4.5, 5.6, 5.7_
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Status,
)
from prep_tracker.domain.validation import ValidationError
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.review_queue import NotDueError, ReviewQueue


@pytest.fixture
def store(tmp_path: Path) -> DataStore:
    """A Data_Store backed by a fresh SQLite file under the per-test tmp dir."""
    return DataStore(tmp_path / "prep.db")


@pytest.fixture
def queue(store: DataStore) -> ReviewQueue:
    """A Review_Queue reading/writing through the per-test :func:`store`."""
    return ReviewQueue(store)


def make_record(
    next_review_date: date,
    *,
    title: str = "Two Sum",
) -> ProblemRecord:
    """A valid, already-scheduled :class:`ProblemRecord` due (or not) on a date.

    Only ``next_review_date`` (the due cutoff for these tests) and ``title``
    (so callers can make records distinguishable) vary; every other field is a
    fixed, valid value so the inserted record round-trips through the store
    unchanged and equality checks pin "the record was not modified". ``id`` is
    ``None`` so :meth:`DataStore.insert` assigns the real one; ``status`` is the
    derived status for ``most_recent_rating`` (Good -> Solved) and
    ``last_reviewed_at`` is ``None`` (never reviewed) so a successful review is a
    visible change.
    """
    return ProblemRecord(
        id=None,
        title=title,
        url="",
        difficulty=Difficulty.Easy,
        pattern="DP",
        company="",
        notes="",
        time_taken_minutes=None,
        status=Status.Solved,
        most_recent_rating=RecallRating.Good,
        ease_factor=Decimal("2.50"),
        interval_days=7,
        repetition_count=1,
        next_review_date=next_review_date,
        created_date=date(2024, 1, 1),
        last_reviewed_at=None,
    )


# ---------------------------------------------------------------------------
# Req 5.6 -- an invalid rating is rejected and the record is left unchanged
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "invalid_rating",
    [
        "Good",  # a plain string that happens to match a member NAME
        "Maybe",  # a plain string that matches nothing
        0,  # a non-string, non-enum value
        None,  # absent rating
    ],
)
def test_review_invalid_rating_rejected_and_record_unchanged(
    store: DataStore, queue: ReviewQueue, invalid_rating: object
) -> None:
    """A non-RecallRating value is rejected, identifies "rating", writes nothing (Req 5.6)."""
    # A DUE record (next_review_date <= today): the ONLY reason to reject here is
    # the invalid rating, never due-ness, so this isolates Req 5.6.
    inserted = store.insert(make_record(date(2024, 1, 1)))
    assert inserted.id is not None

    now = datetime(2024, 1, 1, 12, 0, 0)
    result = queue.review(inserted.id, cast(RecallRating, invalid_rating), now)

    # Rejected on the error channel with a list of field-level validation errors
    # (the create-style shape), at least one naming the offending "rating" field.
    assert result.is_err, "an invalid rating must be rejected"
    assert result.value is None, "a rejected review carries no record"
    assert isinstance(result.error, list), "an invalid rating returns list[ValidationError]"
    assert result.error, "the rejection must report at least one error"
    assert all(isinstance(e, ValidationError) for e in result.error)
    assert any(e.field == "rating" for e in result.error), (
        "the error must identify the offending rating field (Req 5.6)"
    )

    # The stored record is left EXACTLY as inserted -- no write occurred.
    reloaded = store.get(inserted.id)
    assert reloaded is not None
    assert reloaded == inserted, "an invalid rating must not modify the record"
    # Spell out the scheduling/timeline fields the requirement calls out.
    assert reloaded.next_review_date == date(2024, 1, 1)
    assert reloaded.interval_days == 7
    assert reloaded.status is Status.Solved
    assert reloaded.most_recent_rating is RecallRating.Good
    assert reloaded.last_reviewed_at is None, "no review timestamp may be recorded"


# ---------------------------------------------------------------------------
# Req 5.7 -- a review of a not-currently-due record is rejected and unchanged
# ---------------------------------------------------------------------------


def test_review_not_due_record_rejected_and_record_unchanged(
    store: DataStore, queue: ReviewQueue
) -> None:
    """Reviewing a future-dated record returns NotDueError and writes nothing (Req 5.7)."""
    # next_review_date is AFTER today, so the record is not currently due.
    inserted = store.insert(make_record(date(2024, 2, 1)))
    assert inserted.id is not None

    now = datetime(2024, 1, 1, 12, 0, 0)  # today = 2024-01-01, before the due date
    result = queue.review(inserted.id, RecallRating.Good, now)

    # Rejected with a NotDueError naming the record's id.
    assert result.is_err, "a not-currently-due record must be rejected"
    assert result.value is None, "a rejected review carries no record"
    assert isinstance(result.error, NotDueError)
    assert result.error.problem_id == inserted.id

    # The stored record is left EXACTLY as inserted -- no reschedule, no write.
    reloaded = store.get(inserted.id)
    assert reloaded is not None
    assert reloaded == inserted, "a not-due review must not modify the record"
    assert reloaded.next_review_date == date(2024, 2, 1), "the due date is untouched"
    assert reloaded.interval_days == 7
    assert reloaded.status is Status.Solved
    assert reloaded.most_recent_rating is RecallRating.Good
    assert reloaded.last_reviewed_at is None, "no review timestamp may be recorded"


# ---------------------------------------------------------------------------
# Req 4.5 -- empty-queue indication
# ---------------------------------------------------------------------------


def test_due_today_empty_store_is_empty(queue: ReviewQueue) -> None:
    """With no records at all, the queue reports the empty-queue indication (Req 4.5)."""
    view = queue.due_today(date(2024, 1, 1))

    assert view.is_empty is True
    assert view.count == 0
    assert view.due == []


def test_due_today_only_future_records_is_empty(
    store: DataStore, queue: ReviewQueue
) -> None:
    """A store holding only future-dated records has nothing due today (Req 4.5)."""
    store.insert(make_record(date(2024, 2, 1), title="Future A"))
    store.insert(make_record(date(2024, 3, 15), title="Future B"))

    view = queue.due_today(date(2024, 1, 1))

    assert view.is_empty is True, "no record is due, so the queue is empty"
    assert view.count == 0
    assert view.due == []


def test_due_today_with_due_record_is_not_empty(
    store: DataStore, queue: ReviewQueue
) -> None:
    """Contrast: a due record makes the queue non-empty (Req 4.5 is meaningful)."""
    store.insert(make_record(date(2024, 1, 1), title="Due Today"))

    view = queue.due_today(date(2024, 1, 1))

    assert view.is_empty is False, "a due record means the queue is not empty"
    assert view.count == 1
    assert len(view.due) == 1
    assert view.due[0].title == "Due Today"


# ---------------------------------------------------------------------------
# Contrast -- a valid review of a due record succeeds (so rejections matter)
# ---------------------------------------------------------------------------


def test_review_valid_rating_on_due_record_succeeds(
    store: DataStore, queue: ReviewQueue
) -> None:
    """A real RecallRating on a due record is accepted and persists a change.

    Establishes that ``review`` does write on the happy path, so the Req 5.6 /
    Req 5.7 rejections above are a real difference in behaviour rather than a
    method that never succeeds.
    """
    inserted = store.insert(make_record(date(2024, 1, 1)))
    assert inserted.id is not None

    now = datetime(2024, 1, 1, 12, 0, 0)
    result = queue.review(inserted.id, RecallRating.Good, now)

    assert result.is_ok, "a valid review of a due record must be accepted"
    updated = result.value
    assert updated is not None

    # The review actually took effect and was persisted: the timestamp is now
    # recorded and the record was rescheduled forward (next_review_date > today).
    reloaded = store.get(inserted.id)
    assert reloaded is not None
    assert reloaded.last_reviewed_at is not None, "the review timestamp is recorded"
    assert reloaded.next_review_date > date(2024, 1, 1), "the record was rescheduled"
    assert reloaded != inserted, "a successful review changes the stored record"
