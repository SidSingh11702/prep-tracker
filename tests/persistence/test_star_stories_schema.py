"""Unit tests for the optional ``star_stories`` schema + model (Task 16.1).

Validates the additive Requirement 13 schema piece:

* ``apply_schema`` creates the ``star_stories`` table (Req 13.1);
* a story inserts with a title and a competency tag (Req 13.1);
* the NOT NULL constraints reject a missing title and a missing competency
  (the schema half of Req 13.4 / 13.5; full validation lives in the service);
* the schema stays idempotent and the core ``problems`` / ``review_events``
  tables plus the other optional ``system_design_topics`` table are still
  created (no regression);
* the ``StarStory`` domain model imports and instantiates.

These mirror the style of ``test_system_design_schema.py`` (in-memory
connection, single isolated constraint violations, sqlite_master introspection).

_Requirements: 13.1_
"""

from __future__ import annotations

import sqlite3

import pytest

from prep_tracker.domain.models import StarStory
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
# Schema creation (Req 13.1) + no regression on the core / other optional tables
# ---------------------------------------------------------------------------


def test_apply_schema_creates_star_stories_table() -> None:
    conn = _connect()
    assert "star_stories" in _table_names(conn)


def test_core_and_other_optional_tables_still_created() -> None:
    # Adding the additive table must not drop the core schema or the previously
    # added optional table (no regression).
    conn = _connect()
    assert {
        "problems",
        "review_events",
        "system_design_topics",
        "star_stories",
    } <= _table_names(conn)


def test_apply_schema_is_idempotent_with_star_stories() -> None:
    conn = _connect()
    # Re-applying must not raise (every statement uses IF NOT EXISTS) ...
    apply_schema(conn)
    apply_schema(conn)
    # ... and the table is still present exactly once.
    (count,) = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master "
        "WHERE type = 'table' AND name = 'star_stories'"
    ).fetchone()
    assert count == 1


# ---------------------------------------------------------------------------
# Valid insert (Req 13.1) and NOT NULL enforcement
# ---------------------------------------------------------------------------


def test_valid_star_story_inserts() -> None:
    conn = _connect()
    conn.execute(
        "INSERT INTO star_stories (title, competency) VALUES (?, ?)",
        ("Led the migration", "Leadership"),
    )
    row = conn.execute("SELECT title, competency FROM star_stories").fetchone()
    assert row == ("Led the migration", "Leadership")


def test_title_not_null_is_enforced() -> None:
    conn = _connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO star_stories (title, competency) VALUES (?, ?)",
            (None, "Leadership"),
        )


def test_competency_not_null_is_enforced() -> None:
    conn = _connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO star_stories (title, competency) VALUES (?, ?)",
            ("Led the migration", None),
        )


# ---------------------------------------------------------------------------
# Domain model (Req 13.1)
# ---------------------------------------------------------------------------


def test_star_story_model_instantiates() -> None:
    story = StarStory(id=None, title="Resolved an outage", competency="Ownership")
    assert story.id is None
    assert story.title == "Resolved an outage"
    assert story.competency == "Ownership"
