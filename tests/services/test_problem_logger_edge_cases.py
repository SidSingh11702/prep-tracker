"""Unit tests for Problem_Logger edge cases (Task 8.5).

These are example-based unit tests that pin the two edge behaviours the
property tests intentionally don't cover for :class:`ProblemLogger`
(``services/problem_logger.py``):

* **Omitted optional fields default to empty/unset (Req 1.6).** A submission
  that sets only the required fields (title, rating, difficulty) must produce a
  :class:`~prep_tracker.domain.models.ProblemRecord` whose optional text fields
  (url, pattern, company, notes) are the empty string and whose
  ``time_taken_minutes`` stays unset (``None``) -- both on the returned record
  and after a persist-then-reload round-trip.
* **Editing a non-existent record returns not-found (Req 2.5).** ``edit`` on an
  id that no stored record carries returns ``Result.err(NotFoundError(...))``
  identifying that id and writes nothing; the stored record set is unchanged.

Each test builds a real :class:`DataStore` over a fresh per-test SQLite file
(pytest's function-scoped ``tmp_path``) plus a :class:`ProblemLogger`, so the
defaults and the not-found rejection are exercised through the genuine
create/edit/persist path -- no mocks.

_Requirements: 1.6, 2.5_
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from prep_tracker.domain.models import (
    Difficulty,
    EditFields,
    RecallRating,
    Submission,
)
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.problem_logger import NotFoundError, ProblemLogger

# A fixed creation date; its value is irrelevant to these edge cases (defaults
# and not-found are independent of the schedule), so a constant keeps tests cheap.
_TODAY = date(2024, 1, 1)


@pytest.fixture
def store(tmp_path: Path) -> DataStore:
    """A Data_Store backed by a fresh SQLite file under the per-test tmp dir."""
    return DataStore(tmp_path / "prep.db")


@pytest.fixture
def logger(store: DataStore) -> ProblemLogger:
    """A Problem_Logger writing through the per-test :func:`store`."""
    return ProblemLogger(store)


def _required_only() -> Submission:
    """A submission with ONLY the required fields set (all optionals omitted).

    url/pattern/company/notes/time_taken_minutes are left to the
    :class:`~prep_tracker.domain.models.Submission` defaults so the logger must
    carry those defaults onto the created record (Req 1.6).
    """
    return Submission(
        title="Two Sum",
        rating=RecallRating.Good,
        difficulty=Difficulty.Easy,
    )


# ---------------------------------------------------------------------------
# Req 1.6 -- omitted optional fields default to empty / unset
# ---------------------------------------------------------------------------


def test_create_omitted_optionals_default_on_returned_record(
    logger: ProblemLogger,
) -> None:
    """Omitted url/pattern/company/notes are "" and time taken stays None (Req 1.6)."""
    result = logger.create(_required_only(), today=_TODAY)

    assert result.is_ok, "a submission with all required fields must be accepted"
    record = result.value
    assert record is not None

    # Omitted optional text fields default to the empty string.
    assert record.url == ""
    assert record.pattern == ""
    assert record.company == ""
    assert record.notes == ""
    # Omitted time taken stays unset.
    assert record.time_taken_minutes is None


def test_create_omitted_optionals_round_trip_through_store(
    store: DataStore, logger: ProblemLogger
) -> None:
    """The empty-string / None defaults survive a persist-then-reload (Req 1.6, 7.6)."""
    result = logger.create(_required_only(), today=_TODAY)
    assert result.is_ok
    record = result.value
    assert record is not None
    assert record.id is not None, "a persisted record carries its assigned id"

    loaded = store.get(record.id)
    assert loaded is not None, "the created record must be retrievable from the store"

    # The persisted record shows the same omitted-field defaults.
    assert loaded.url == ""
    assert loaded.pattern == ""
    assert loaded.company == ""
    assert loaded.notes == ""
    assert loaded.time_taken_minutes is None


def test_create_explicit_empty_optionals_match_omitted(logger: ProblemLogger) -> None:
    """Passing url=""/pattern=""/... explicitly yields the same result as omitting them.

    Confirms the defaults aren't a special "omitted" sentinel: an explicit empty
    string / ``None`` produces an identical stored shape (Req 1.6).
    """
    omitted = logger.create(_required_only(), today=_TODAY)
    explicit = logger.create(
        Submission(
            title="Two Sum",
            rating=RecallRating.Good,
            difficulty=Difficulty.Easy,
            url="",
            pattern="",
            company="",
            notes="",
            time_taken_minutes=None,
        ),
        today=_TODAY,
    )

    assert omitted.is_ok and explicit.is_ok
    o, e = omitted.value, explicit.value
    assert o is not None and e is not None

    optionals_omitted = (o.url, o.pattern, o.company, o.notes, o.time_taken_minutes)
    optionals_explicit = (e.url, e.pattern, e.company, e.notes, e.time_taken_minutes)
    assert optionals_omitted == optionals_explicit == ("", "", "", "", None)


# ---------------------------------------------------------------------------
# Req 2.5 -- editing a non-existent record returns a not-found error
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("missing_id", [999, 0, -1])
def test_edit_missing_id_on_empty_store_returns_not_found(
    store: DataStore, logger: ProblemLogger, missing_id: int
) -> None:
    """Editing an id no record carries returns NotFoundError and writes nothing (Req 2.5)."""
    assert store.load_all() == [], "store starts empty"

    result = logger.edit(missing_id, EditFields(title="New Title"))

    assert result.is_err, "editing a non-existent record must be rejected"
    assert result.value is None, "a rejected edit carries no record"
    assert isinstance(result.error, NotFoundError)
    assert result.error.problem_id == missing_id

    # Nothing was written.
    assert store.load_all() == [], "a not-found edit must not create a record"


def test_edit_missing_id_leaves_existing_records_unchanged(
    store: DataStore, logger: ProblemLogger
) -> None:
    """A not-found edit leaves an unrelated, already-stored record untouched (Req 2.5)."""
    created = logger.create(_required_only(), today=_TODAY)
    assert created.is_ok
    before = store.load_all()
    assert len(before) == 1, "the seed record must have persisted"

    result = logger.edit(999, EditFields(title="Changed", notes="should not apply"))

    assert result.is_err
    assert isinstance(result.error, NotFoundError)
    assert result.error.problem_id == 999

    after = store.load_all()
    assert after == before, "a not-found edit must not modify any stored record"


def test_edit_existing_record_succeeds(
    store: DataStore, logger: ProblemLogger
) -> None:
    """Contrast: editing an existing record succeeds and persists the change (Req 2.1).

    Establishes that ``edit`` does write on the happy path, so the not-found
    rejection above is a real difference in behaviour rather than an edit method
    that never persists.
    """
    created = logger.create(_required_only(), today=_TODAY)
    assert created.is_ok
    record = created.value
    assert record is not None and record.id is not None

    result = logger.edit(record.id, EditFields(title="Two Sum II", notes="revisited"))

    assert result.is_ok, "editing an existing record must succeed"
    updated = result.value
    assert updated is not None
    assert updated.title == "Two Sum II"
    assert updated.notes == "revisited"

    # The change is persisted.
    loaded = store.get(record.id)
    assert loaded is not None
    assert loaded.title == "Two Sum II"
    assert loaded.notes == "revisited"
