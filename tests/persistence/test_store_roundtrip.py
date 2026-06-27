"""Property test: persist-then-load round-trip preserves a Problem_Record (Property 9).

This module isolates **Property 9** from the design's correctness properties so
a failure here points squarely at the :class:`~prep_tracker.persistence.store.DataStore`
serialization round-trip rather than at any of the domain computations (which
have their own modules under ``tests/domain``).

Property 9 - *Persist-then-load round-trip preserves a Problem_Record*
    For any valid ``ProblemRecord``, persisting it via ``DataStore.insert`` and
    then loading it back via ``DataStore.get`` returns a record whose title,
    URL, Problem_Difficulty, Pattern, company tag, Status, most-recent rating,
    time taken, notes, Interval and Repetition_Count each equal the originals
    (including empty strings and unset time taken); whose Ease_Factor equals the
    original when both are rounded to two decimal places; whose Next_Review_Date
    and created date are the same calendar date; and whose review timestamp
    equals the original to one-second precision or is empty when the original is
    empty.

**Validates: Requirements 7.6, 7.7, 7.8** - the three persistence round-trip
acceptance criteria, consolidated into one universally-quantified property and
exercised over arbitrary records from :func:`tests.strategies.problem_records`.

Test harness note (why no pytest fixture):
    Hypothesis runs the test body once per generated example, so a single
    shared, function-scoped temp database would be reused across every example
    and Hypothesis would raise ``HealthCheck.function_scoped_fixture``. Instead a
    *fresh* SQLite database is created **inside the test body** for every example
    via :class:`tempfile.TemporaryDirectory`, which both isolates each example
    and sidesteps the health check entirely. The context manager cleans the
    directory (and its database file) up after each example. The per-example
    deadline is disabled because the work is real disk I/O (create file + schema,
    one insert, one read) whose timing is not what this property is asserting.

Implemented in Task 6.3 of the implementation plan.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings

from prep_tracker.domain.models import ProblemRecord
from prep_tracker.domain.rounding import quantize_ease
from prep_tracker.persistence.store import DataStore
from tests.strategies import problem_records


@settings(max_examples=100, deadline=None)
@given(record=problem_records())
def test_persist_then_load_round_trip(record: ProblemRecord) -> None:
    # Feature: interview-prep-tracker, Property 9: Persist-then-load round-trip preserves a Problem_Record
    """insert(record) then get(id) returns an equal record per the round-trip contract."""
    # A fresh database per example keeps examples isolated and avoids the
    # function-scoped-fixture health check (see the module docstring).
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "round_trip.db")

        # Persist (assigns an id; the incoming record's id may be None) ...
        persisted = store.insert(record)
        # ... and load it straight back.
        loaded = store.get(persisted.id)

    assert loaded is not None, "a just-inserted record must load back"

    # --- exact-equality fields, including "" and None (Req 7.6) -----------
    # Text / enum metadata: exact equality, empty strings preserved verbatim.
    assert loaded.title == record.title
    assert loaded.url == record.url
    assert loaded.pattern == record.pattern
    assert loaded.company == record.company
    assert loaded.notes == record.notes
    assert loaded.difficulty == record.difficulty
    assert loaded.status == record.status
    assert loaded.most_recent_rating == record.most_recent_rating

    # time taken: int or None (unset) preserved exactly.
    assert loaded.time_taken_minutes == record.time_taken_minutes

    # scheduling integers: exact equality.
    assert loaded.interval_days == record.interval_days
    assert loaded.repetition_count == record.repetition_count

    # --- ease factor: equal at two decimal places (Req 7.7) ---------------
    assert quantize_ease(loaded.ease_factor) == quantize_ease(record.ease_factor)

    # --- dates: same calendar date (Req 7.8) ------------------------------
    assert loaded.next_review_date == record.next_review_date
    assert loaded.created_date == record.created_date

    # --- review timestamp: 1-second precision, or both empty (Req 7.8) ----
    if record.last_reviewed_at is None:
        assert loaded.last_reviewed_at is None
    else:
        assert loaded.last_reviewed_at == record.last_reviewed_at.replace(microsecond=0)
