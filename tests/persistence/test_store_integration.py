"""Integration / smoke tests for the Data_Store boundary (Task 6.4).

These are *not* property-based tests. They drive the real
:class:`~prep_tracker.persistence.store.DataStore` against a real, temporary
SQLite file on disk (via the function-scoped ``tmp_path`` fixture) to exercise
the I/O behaviours that the round-trip property test (Task 6.3) deliberately
does not cover:

* schema and file auto-creation at the fixed path (Req 7.1, 7.2);
* a write committing before the call returns, and a full reload across a fresh
  store instance / "restart" (Req 7.3, 7.4);
* a failed write raising :class:`StoreWriteError` while leaving the last
  committed state intact (Req 7.5);
* loading a corrupt / non-SQLite file raising :class:`StoreLoadError` (Req 7.9).

Deterministic, hand-built records are used throughout (rather than Hypothesis
strategies) so each assertion pins an observable, named outcome.

_Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.9_
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Status,
)
from prep_tracker.persistence.store import DataStore, StoreLoadError, StoreWriteError


# ---------------------------------------------------------------------------
# Helper: build a valid, fully-populated ProblemRecord for deterministic cases.
#
# Defaults form a single internally-consistent record (Good rating -> Solved
# status). Individual tests override only the fields they care about.
# ---------------------------------------------------------------------------


def make_record(
    *,
    title: str = "Two Sum",
    url: str = "",
    difficulty: Difficulty = Difficulty.Easy,
    pattern: str = "",
    company: str = "",
    notes: str = "",
    time_taken_minutes: int | None = None,
    status: Status = Status.Solved,
    most_recent_rating: RecallRating = RecallRating.Good,
    ease_factor: Decimal = Decimal("2.50"),
    interval_days: int = 7,
    repetition_count: int = 1,
    next_review_date: date = date(2024, 1, 8),
    created_date: date = date(2024, 1, 1),
    last_reviewed_at: datetime | None = None,
) -> ProblemRecord:
    """Construct a valid (unpersisted) ``ProblemRecord`` with ``id=None``."""
    return ProblemRecord(
        id=None,
        title=title,
        url=url,
        difficulty=difficulty,
        pattern=pattern,
        company=company,
        notes=notes,
        time_taken_minutes=time_taken_minutes,
        status=status,
        most_recent_rating=most_recent_rating,
        ease_factor=ease_factor,
        interval_days=interval_days,
        repetition_count=repetition_count,
        next_review_date=next_review_date,
        created_date=created_date,
        last_reviewed_at=last_reviewed_at,
    )


def _table_names(db_path: Path) -> set[str]:
    """Open ``db_path`` directly and return its user table names."""
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    finally:
        conn.close()
    return {name for (name,) in rows}


# ---------------------------------------------------------------------------
# 1. File + schema auto-creation at the fixed path (Req 7.1, 7.2)
# ---------------------------------------------------------------------------


def test_constructing_store_creates_db_file_and_schema(tmp_path: Path) -> None:
    """A missing db file is created with its schema on construction (Req 7.2)."""
    db_path = tmp_path / "prep.db"
    assert not db_path.exists()

    DataStore(db_path)

    # The fixed-path file now exists ...
    assert db_path.exists()
    # ... and carries both tables the schema defines.
    assert {"problems", "review_events"} <= _table_names(db_path)


def test_creates_parent_directory_when_absent(tmp_path: Path) -> None:
    """The store creates missing parent directories for the fixed path (Req 7.2)."""
    db_path = tmp_path / "nested" / "dir" / "prep.db"
    assert not db_path.parent.exists()

    DataStore(db_path)

    assert db_path.exists()


def test_fixed_path_is_reused_across_store_instances(tmp_path: Path) -> None:
    """Two stores at the same fixed path share the same data (Req 7.1)."""
    db_path = tmp_path / "prep.db"

    store_a = DataStore(db_path)
    store_a.insert(make_record(title="Shared Across Sessions"))

    # A second store at the SAME fixed path sees the first store's data.
    store_b = DataStore(db_path)
    records = store_b.load_all()

    assert store_b.db_path == db_path
    assert [r.title for r in records] == ["Shared Across Sessions"]


# ---------------------------------------------------------------------------
# 2. Write-then-reopen and full reload (Req 7.3, 7.4)
# ---------------------------------------------------------------------------


def test_insert_commits_before_returning_and_survives_reopen(tmp_path: Path) -> None:
    """insert() commits before returning; a fresh store reloads both rows (Req 7.3, 7.4)."""
    db_path = tmp_path / "prep.db"

    # "Session 1": insert two records, then discard the store instance.
    store1 = DataStore(db_path)
    store1.insert(
        make_record(
            title="Record One",
            difficulty=Difficulty.Easy,
            pattern="DFS",
            interval_days=7,
            created_date=date(2024, 1, 1),
            next_review_date=date(2024, 1, 8),
        )
    )
    store1.insert(
        make_record(
            title="Record Two",
            difficulty=Difficulty.Medium,
            pattern="BFS",
            most_recent_rating=RecallRating.Hard,
            status=Status.Needs_Work,
            ease_factor=Decimal("2.35"),
            interval_days=3,
            created_date=date(2024, 2, 1),
            next_review_date=date(2024, 2, 4),
        )
    )
    del store1

    # "Session 2": a brand-new store at the same path performs a full reload.
    store2 = DataStore(db_path)
    loaded = store2.load_all()

    assert len(loaded) == 2
    # load_all() orders by id, so insertion order is preserved.
    first, second = loaded
    assert first.title == "Record One"
    assert first.difficulty == Difficulty.Easy
    assert first.pattern == "DFS"
    assert first.interval_days == 7
    assert first.next_review_date == date(2024, 1, 8)

    assert second.title == "Record Two"
    assert second.difficulty == Difficulty.Medium
    assert second.status == Status.Needs_Work
    assert second.ease_factor == Decimal("2.35")


def test_update_persists_across_reopen(tmp_path: Path) -> None:
    """update() changes are committed and visible after reopening (Req 7.3)."""
    db_path = tmp_path / "prep.db"

    store1 = DataStore(db_path)
    persisted = store1.insert(
        make_record(title="Editable", notes="before", pattern="Greedy", interval_days=7)
    )

    # Change a non-id metadata field and a scheduling field, then persist.
    store1.update(replace(persisted, notes="after", interval_days=30))

    # Reopen with a fresh store and confirm the change was loaded.
    store2 = DataStore(db_path)
    reloaded = store2.get(persisted.id)

    assert reloaded is not None
    assert reloaded.notes == "after"
    assert reloaded.interval_days == 30
    # Untouched fields are preserved.
    assert reloaded.pattern == "Greedy"
    assert reloaded.title == "Editable"


# ---------------------------------------------------------------------------
# 3. append_review_event + activity_dates (light integration check)
# ---------------------------------------------------------------------------


def test_append_review_event_contributes_to_activity_dates(tmp_path: Path) -> None:
    """A review event's date joins the created date in activity_dates()."""
    db_path = tmp_path / "prep.db"
    store = DataStore(db_path)

    created = date(2024, 3, 4)
    reviewed = date(2024, 3, 9)

    persisted = store.insert(make_record(title="Reviewed Later", created_date=created))
    store.append_review_event(
        persisted.id, datetime(reviewed.year, reviewed.month, reviewed.day, 9, 30), RecallRating.Good
    )

    assert store.activity_dates() == {created, reviewed}


# ---------------------------------------------------------------------------
# 5. Read-only DB write raises StoreWriteError and preserves state (Req 7.5)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="read-only file/dir permissions are not enforced for the root user",
)
def test_write_to_readonly_db_raises_and_preserves_state(tmp_path: Path) -> None:
    """A failed write raises StoreWriteError and the committed state is intact (Req 7.5).

    Mechanism: after committing one record, the database file is made read-only
    (``0o444``) *and* its parent directory is made read-only (``0o555``). The
    latter is what reliably forces failure on macOS/Linux because SQLite's
    default rollback-journal mode must create a ``<db>-journal`` file in the
    directory to begin a write transaction; a read-only directory blocks that,
    so the INSERT fails and the store maps the ``sqlite3`` error to
    ``StoreWriteError``. Permissions are always restored in ``finally`` so
    ``tmp_path`` cleanup (and any reads afterwards) still work.
    """
    db_path = tmp_path / "prep.db"
    store = DataStore(db_path)

    # Commit some state we expect to survive the failed write.
    store.insert(make_record(title="Committed Problem", notes="original"))
    before = store.load_all()
    assert len(before) == 1

    # Make the file and its directory read-only so the next write cannot commit.
    db_path.chmod(0o444)
    tmp_path.chmod(0o555)
    try:
        with pytest.raises(StoreWriteError):
            store.insert(make_record(title="Should Not Persist"))
    finally:
        # Restore directory first (so the file is reachable), then the file.
        tmp_path.chmod(0o755)
        db_path.chmod(0o644)

    # The last successfully persisted state is retained: exactly the original.
    after = store.load_all()
    assert len(after) == 1
    assert after[0].title == "Committed Problem"
    assert after[0].notes == "original"


# ---------------------------------------------------------------------------
# 6. Corrupt / non-db file raises StoreLoadError on load (Req 7.9)
# ---------------------------------------------------------------------------


def test_load_all_on_corrupt_file_raises_store_load_error(tmp_path: Path) -> None:
    """A non-SQLite file surfaces a StoreLoadError on load_all() (Req 7.9)."""
    corrupt_path = tmp_path / "corrupt.db"
    # Bytes that are not a valid SQLite header ("SQLite format 3\\000").
    corrupt_path.write_bytes(b"this is not a database\n" * 16)

    # Construction intentionally swallows the invalid-db error (see store docs).
    store = DataStore(corrupt_path)

    # The typed error surfaces on the operation that actually reads the data.
    with pytest.raises(StoreLoadError):
        store.load_all()


def test_get_on_corrupt_file_raises_store_load_error(tmp_path: Path) -> None:
    """get() on a non-SQLite file also surfaces StoreLoadError (Req 7.9)."""
    corrupt_path = tmp_path / "corrupt.db"
    corrupt_path.write_bytes(os.urandom(2048))

    store = DataStore(corrupt_path)

    with pytest.raises(StoreLoadError):
        store.get(1)
