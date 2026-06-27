"""Unit tests for the SQLite schema DDL (Task 6.1).

Validates Requirement 7.2: applying the schema to a fresh connection creates
the ``problems`` and ``review_events`` tables plus their indexes, the operation
is idempotent, and the CHECK constraints reject out-of-domain enum values and
the scheduling floors.
"""

from __future__ import annotations

import sqlite3

import pytest

from prep_tracker.persistence.schema import SCHEMA_SQL, apply_schema


# A row that satisfies every NOT NULL column and CHECK constraint. Individual
# tests copy this and corrupt exactly one field to isolate a single violation.
VALID_PROBLEM = {
    "title": "Two Sum",
    "url": "",
    "difficulty": "Easy",
    "pattern": "",
    "company": "",
    "notes": "",
    "time_taken_minutes": None,
    "status": "Solved",
    "most_recent_rating": "Good",
    "ease_factor": 2.5,
    "interval_days": 1,
    "repetition_count": 0,
    "next_review_date": "2024-01-01",
    "created_date": "2024-01-01",
    "last_reviewed_at": None,
}


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    apply_schema(conn)
    return conn


def _insert_problem(conn: sqlite3.Connection, **overrides: object) -> None:
    row = {**VALID_PROBLEM, **overrides}
    columns = ", ".join(row)
    placeholders = ", ".join(f":{name}" for name in row)
    conn.execute(f"INSERT INTO problems ({columns}) VALUES ({placeholders})", row)


def _names(conn: sqlite3.Connection, kind: str) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = ?", (kind,)
    ).fetchall()
    return {name for (name,) in rows}


def test_apply_schema_creates_both_tables() -> None:
    conn = _connect()
    assert {"problems", "review_events"} <= _names(conn, "table")


def test_apply_schema_creates_both_indexes() -> None:
    conn = _connect()
    assert {
        "idx_problems_next_review",
        "idx_review_events_problem",
    } <= _names(conn, "index")


def test_apply_schema_is_idempotent() -> None:
    conn = _connect()
    # Applying again must not raise (every statement uses IF NOT EXISTS).
    apply_schema(conn)
    apply_schema(conn)
    assert {"problems", "review_events"} <= _names(conn, "table")


def test_valid_problem_row_inserts() -> None:
    conn = _connect()
    _insert_problem(conn)
    (count,) = conn.execute("SELECT COUNT(*) FROM problems").fetchone()
    assert count == 1


@pytest.mark.parametrize(
    "field, bad_value",
    [
        ("difficulty", "Trivial"),
        ("status", "Done"),
        ("most_recent_rating", "Meh"),
        ("interval_days", 0),
        ("interval_days", -1),
        ("repetition_count", -1),
    ],
)
def test_check_constraints_reject_bad_values(field: str, bad_value: object) -> None:
    conn = _connect()
    with pytest.raises(sqlite3.IntegrityError):
        _insert_problem(conn, **{field: bad_value})


def test_review_events_rating_check_rejects_bad_value() -> None:
    conn = _connect()
    _insert_problem(conn)
    (problem_id,) = conn.execute("SELECT id FROM problems").fetchone()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO review_events (problem_id, reviewed_at, rating) "
            "VALUES (?, ?, ?)",
            (problem_id, "2024-01-01T09:00:00", "Nope"),
        )


def test_review_events_accepts_valid_rating() -> None:
    conn = _connect()
    _insert_problem(conn)
    (problem_id,) = conn.execute("SELECT id FROM problems").fetchone()
    conn.execute(
        "INSERT INTO review_events (problem_id, reviewed_at, rating) VALUES (?, ?, ?)",
        (problem_id, "2024-01-01T09:00:00", "Good"),
    )
    (count,) = conn.execute("SELECT COUNT(*) FROM review_events").fetchone()
    assert count == 1


def test_schema_sql_contains_if_not_exists() -> None:
    # Guards the idempotency contract at the DDL-text level: every CREATE
    # statement must use IF NOT EXISTS so applying the schema is repeatable.
    # Comparing the two counts keeps this robust as additive tables are added.
    assert SCHEMA_SQL.count("IF NOT EXISTS") == SCHEMA_SQL.count("CREATE ")
    assert SCHEMA_SQL.count("IF NOT EXISTS") >= 4
