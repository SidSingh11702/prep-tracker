"""Unit tests for the notes-reveal behaviour during review (Task 19.2).

These are example-based unit tests for the optional "solution snippets during
review" capability (Requirement 16) on
:class:`~prep_tracker.services.review_queue.ReviewQueue`
(``services/review_queue.py``). They pin the three reveal behaviours plus the
not-found error channel:

* **Hidden by default (Req 16.1).** ``open_for_review`` returns a
  :class:`~prep_tracker.services.review_queue.ReviewCardView` that carries the
  visible review fields but **structurally omits** the notes text: there is no
  notes-text field on the view and no field of the view holds the stored notes
  string. The view's ``notes_hidden`` flag is ``True`` and ``notes_available``
  reports only *whether* notes exist (non-empty stored notes), never their
  content.
* **Revealed on request, non-empty (Req 16.2).** ``reveal_notes`` surfaces the
  stored notes as ``RevealedNotes(text=<notes>, is_empty=False)``.
* **Empty-notes indication (Req 16.3).** When the stored notes are the empty
  string, ``reveal_notes`` returns the empty-notes *indication*
  ``RevealedNotes(text=None, is_empty=True)`` -- ``text`` is ``None``, not ``""``
  -- so the caller renders a distinct "no notes" message rather than blank
  output.
* **Not found.** Both methods return ``Result.err(NotFoundError(...))`` (never
  raised) naming the unknown id.

Each test builds a real :class:`~prep_tracker.persistence.store.DataStore` over a
fresh per-test SQLite file (pytest's function-scoped ``tmp_path``) plus a
:class:`ReviewQueue`, so the reveal behaviour is exercised through the genuine
insert/load path -- no mocks. ``DataStore.insert`` assigns the real ``id``.

_Requirements: 16.1, 16.2, 16.3_
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Status,
)
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.problem_logger import NotFoundError
from prep_tracker.services.review_queue import (
    ReviewCardView,
    ReviewQueue,
    RevealedNotes,
)


@pytest.fixture
def store(tmp_path: Path) -> DataStore:
    """A Data_Store backed by a fresh SQLite file under the per-test tmp dir."""
    return DataStore(tmp_path / "prep.db")


@pytest.fixture
def queue(store: DataStore) -> ReviewQueue:
    """A Review_Queue reading/writing through the per-test :func:`store`."""
    return ReviewQueue(store)


def make_record(notes: str, *, title: str = "Two Sum") -> ProblemRecord:
    """A valid :class:`ProblemRecord` carrying the given ``notes`` and ``title``.

    Only ``notes`` (the value under test) and ``title`` vary; every other field
    is a fixed, valid value so the inserted record round-trips through the store
    unchanged. ``id`` is ``None`` so :meth:`DataStore.insert` assigns the real
    one.
    """
    return ProblemRecord(
        id=None,
        title=title,
        url="",
        difficulty=Difficulty.Easy,
        pattern="DP",
        company="",
        notes=notes,
        time_taken_minutes=None,
        status=Status.Solved,
        most_recent_rating=RecallRating.Good,
        ease_factor=Decimal("2.50"),
        interval_days=7,
        repetition_count=1,
        next_review_date=date(2024, 1, 8),
        created_date=date(2024, 1, 1),
        last_reviewed_at=None,
    )


# ---------------------------------------------------------------------------
# Req 16.1 -- notes are hidden by default when a record is opened for review
# ---------------------------------------------------------------------------


def test_open_for_review_structurally_omits_notes_text(
    store: DataStore, queue: ReviewQueue
) -> None:
    """open_for_review returns a view that does not carry the notes text (Req 16.1)."""
    secret = "my secret approach"
    inserted = store.insert(make_record(secret))
    assert inserted.id is not None

    result = queue.open_for_review(inserted.id)

    assert result.is_ok, "opening an existing record for review must succeed"
    view = result.value
    assert view is not None
    assert isinstance(view, ReviewCardView)

    # The view STRUCTURALLY omits the notes text: there is no notes-text field
    # on the dataclass (only notes_available / notes_hidden flags), and no field
    # of the view holds the stored notes string. "Hidden" is a property of the
    # value's shape, not a convention the caller must remember.
    field_names = {f.name for f in dataclasses.fields(view)}
    assert "notes" not in field_names, "the view must not expose a notes-text field"
    assert not hasattr(view, "notes")
    field_values = [getattr(view, name) for name in field_names]
    assert secret not in field_values, "the notes text must not appear in any field"

    # The hidden flag is set and the availability hint reports notes DO exist
    # (without exposing their content).
    assert view.notes_hidden is True
    assert view.notes_available is True


def test_open_for_review_exposes_correct_visible_fields(
    store: DataStore, queue: ReviewQueue
) -> None:
    """The review card carries the visible metadata/status fields verbatim (Req 16.1)."""
    inserted = store.insert(make_record("my secret approach", title="Coin Change"))
    assert inserted.id is not None

    view = queue.open_for_review(inserted.id).value
    assert view is not None

    # Every visible field matches the stored record exactly.
    assert view.problem_id == inserted.id
    assert view.title == "Coin Change"
    assert view.url == inserted.url
    assert view.difficulty is Difficulty.Easy
    assert view.pattern == "DP"
    assert view.company == inserted.company
    assert view.status is Status.Solved
    assert view.time_taken_minutes is None


def test_open_for_review_notes_available_false_when_notes_empty(
    store: DataStore, queue: ReviewQueue
) -> None:
    """Empty stored notes -> notes_available is False, still notes_hidden (Req 16.1)."""
    inserted = store.insert(make_record(""))
    assert inserted.id is not None

    view = queue.open_for_review(inserted.id).value
    assert view is not None

    # No notes to reveal, so the availability hint is False; the text is still
    # absent and the hidden flag still set.
    assert view.notes_available is False
    assert view.notes_hidden is True
    assert "notes" not in {f.name for f in dataclasses.fields(view)}


# ---------------------------------------------------------------------------
# Req 16.2 -- non-empty notes are revealed on request
# ---------------------------------------------------------------------------


def test_reveal_notes_returns_text_for_non_empty_notes(
    store: DataStore, queue: ReviewQueue
) -> None:
    """reveal_notes surfaces the stored notes when they are non-empty (Req 16.2)."""
    inserted = store.insert(make_record("my approach"))
    assert inserted.id is not None

    result = queue.reveal_notes(inserted.id)

    assert result.is_ok, "revealing notes for an existing record must succeed"
    revealed = result.value
    assert revealed is not None
    assert isinstance(revealed, RevealedNotes)
    assert revealed.is_empty is False
    assert revealed.text == "my approach"


# ---------------------------------------------------------------------------
# Req 16.3 -- empty notes reveal as an empty-notes indication (not "")
# ---------------------------------------------------------------------------


def test_reveal_notes_empty_indication_for_empty_notes(
    store: DataStore, queue: ReviewQueue
) -> None:
    """reveal_notes returns the empty-notes indication for empty notes (Req 16.3)."""
    inserted = store.insert(make_record(""))
    assert inserted.id is not None

    result = queue.reveal_notes(inserted.id)

    assert result.is_ok, "revealing empty notes must still succeed"
    revealed = result.value
    assert revealed is not None
    assert isinstance(revealed, RevealedNotes)
    # The indication is text=None (NOT the empty string) with is_empty True, so
    # the caller can tell "no notes" apart from blank reveal output.
    assert revealed.is_empty is True
    assert revealed.text is None


# ---------------------------------------------------------------------------
# Not found -- both methods return NotFoundError on the Result error channel
# ---------------------------------------------------------------------------


def test_open_for_review_unknown_id_returns_not_found(queue: ReviewQueue) -> None:
    """Opening an unknown id for review returns NotFoundError naming the id."""
    result = queue.open_for_review(99999)

    assert result.is_err, "an unknown id must be rejected"
    assert result.value is None
    assert isinstance(result.error, NotFoundError)
    assert result.error.problem_id == 99999


def test_reveal_notes_unknown_id_returns_not_found(queue: ReviewQueue) -> None:
    """Revealing notes for an unknown id returns NotFoundError naming the id."""
    result = queue.reveal_notes(99999)

    assert result.is_err, "an unknown id must be rejected"
    assert result.value is None
    assert isinstance(result.error, NotFoundError)
    assert result.error.problem_id == 99999
