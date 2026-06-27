"""Unit tests for the optional ``imported_sessions`` schema + model (Task 21.1).

Validates the additive Requirement 18 schema piece:

* ``apply_schema`` creates the ``imported_sessions`` table (Req 18.1);
* a session inserts with a calendar date and a whole-minute duration (Req 18.1);
* the CHECK constraint accepts the inclusive 0-1440 range (including a
  zero-duration session) and rejects out-of-range values such as 1441 and -1
  (Req 18.1, 18.4);
* the ``source_key`` UNIQUE constraint rejects a duplicate non-NULL key (Req
  18.5) while allowing multiple NULL keys (SQLite treats NULLs as distinct under
  UNIQUE);
* the schema stays idempotent and the core ``problems`` / ``review_events``
  tables plus the other optional ``system_design_topics`` / ``star_stories``
  tables are still created (no regression);
* the ``ImportedSession`` domain model imports and instantiates.

These mirror the style of ``test_system_design_schema.py`` and
``test_star_stories_schema.py`` (in-memory connection, single isolated
constraint violations, sqlite_master introspection).

_Requirements: 18.1_
"""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from prep_tracker.domain.models import ImportedSession
from prep_tracker.persistence.schema import apply_schema


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    apply_schema(conn)
    return conn


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    return {name for (name,) in rows}


# ---------------------------------------------------------------------------
# Schema creation (Req 18.1) + no regression on the core / other optional tables
# ---------------------------------------------------------------------------


def test_apply_schema_creates_imported_sessions_table() -> None:
    conn = _connect()
    assert "imported_sessions" in _table_names(conn)


def test_core_and_other_optional_tables_still_created() -> None:
    # Adding the additive table must not drop the core schema or the previously
    # added optional tables (no regression).
    conn = _connect()
    assert {
        "problems",
        "review_events",
        "system_design_topics",
        "star_stories",
        "imported_sessions",
    } <= _table_names(conn)


def test_apply_schema_is_idempotent_with_imported_sessions() -> None:
    conn = _connect()
    # Re-applying must not raise (every statement uses IF NOT EXISTS) ...
    apply_schema(conn)
    apply_schema(conn)
    # ... and the table is still present exactly once.
    (count,) = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master "
        "WHERE type = 'table' AND name = 'imported_sessions'"
    ).fetchone()
    assert count == 1


# ---------------------------------------------------------------------------
# Valid insert (Req 18.1) and duration range CHECK (Req 18.1, 18.4)
# ---------------------------------------------------------------------------


def test_valid_session_inserts() -> None:
    conn = _connect()
    conn.execute(
        "INSERT INTO imported_sessions (session_date, duration_minutes, source_key) "
        "VALUES (?, ?, ?)",
        ("2024-01-01", 45, "pomodoro:2024-01-01#1"),
    )
    row = conn.execute(
        "SELECT session_date, duration_minutes, source_key FROM imported_sessions"
    ).fetchone()
    assert row == ("2024-01-01", 45, "pomodoro:2024-01-01#1")


@pytest.mark.parametrize("duration", [0, 1, 720, 1439, 1440])
def test_check_accepts_in_range_duration(duration: int) -> None:
    # 0 (a zero-duration session, Req 18.4) and the inclusive upper bound 1440
    # (a full day) must both be accepted.
    conn = _connect()
    conn.execute(
        "INSERT INTO imported_sessions (session_date, duration_minutes) VALUES (?, ?)",
        ("2024-01-01", duration),
    )
    (stored,) = conn.execute(
        "SELECT duration_minutes FROM imported_sessions"
    ).fetchone()
    assert stored == duration


@pytest.mark.parametrize("bad_duration", [1441, -1])
def test_check_rejects_out_of_range_duration(bad_duration: int) -> None:
    conn = _connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO imported_sessions (session_date, duration_minutes) "
            "VALUES (?, ?)",
            ("2024-01-01", bad_duration),
        )


def test_session_date_not_null_is_enforced() -> None:
    conn = _connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO imported_sessions (session_date, duration_minutes) "
            "VALUES (?, ?)",
            (None, 30),
        )


# ---------------------------------------------------------------------------
# source_key UNIQUE dedupe (Req 18.5)
# ---------------------------------------------------------------------------


def test_duplicate_source_key_is_rejected() -> None:
    # Two rows sharing the same non-NULL source_key collide so a re-import
    # records no duplicate (Req 18.5).
    conn = _connect()
    conn.execute(
        "INSERT INTO imported_sessions (session_date, duration_minutes, source_key) "
        "VALUES (?, ?, ?)",
        ("2024-01-01", 25, "dup-key"),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO imported_sessions (session_date, duration_minutes, source_key) "
            "VALUES (?, ?, ?)",
            ("2024-01-02", 50, "dup-key"),
        )


def test_multiple_null_source_keys_are_allowed() -> None:
    # SQLite treats NULLs as distinct under a UNIQUE constraint, so keyless
    # sessions never collide with one another.
    conn = _connect()
    conn.execute(
        "INSERT INTO imported_sessions (session_date, duration_minutes) VALUES (?, ?)",
        ("2024-01-01", 25),
    )
    conn.execute(
        "INSERT INTO imported_sessions (session_date, duration_minutes) VALUES (?, ?)",
        ("2024-01-02", 50),
    )
    (count,) = conn.execute(
        "SELECT COUNT(*) FROM imported_sessions WHERE source_key IS NULL"
    ).fetchone()
    assert count == 2


# ---------------------------------------------------------------------------
# Domain model (Req 18.1)
# ---------------------------------------------------------------------------


def test_imported_session_model_instantiates() -> None:
    session = ImportedSession(
        id=None,
        session_date=date(2024, 1, 1),
        duration_minutes=45,
        source_key="pomodoro:2024-01-01#1",
    )
    assert session.id is None
    assert session.session_date == date(2024, 1, 1)
    assert session.duration_minutes == 45
    assert session.source_key == "pomodoro:2024-01-01#1"


def test_imported_session_model_source_key_defaults_to_none() -> None:
    session = ImportedSession(
        id=None, session_date=date(2024, 1, 1), duration_minutes=0
    )
    assert session.source_key is None
    # A zero-duration session is a valid in-memory shape (Req 18.4).
    assert session.duration_minutes == 0
