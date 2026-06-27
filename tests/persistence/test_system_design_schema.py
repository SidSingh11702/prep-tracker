"""Unit tests for the optional ``system_design_topics`` schema + model (Task 15.1).

Validates the additive Requirement 12 schema piece:

* ``apply_schema`` creates the ``system_design_topics`` table (Req 12.1);
* a topic inserts with ``confidence`` defaulting to 0 when omitted (Req 12.1);
* the CHECK constraint accepts the inclusive 0-5 range and rejects out-of-range
  values such as 6 and -1 (Req 12.3);
* the schema stays idempotent and the core ``problems`` / ``review_events``
  tables are still created (no regression);
* the ``SystemDesignTopic`` domain model imports and instantiates with the
  documented confidence default.

These mirror the style of ``test_schema.py`` (in-memory connection, single
isolated CHECK violations, sqlite_master introspection).

_Requirements: 12.1, 12.2, 12.3_
"""

from __future__ import annotations

import sqlite3

import pytest

from prep_tracker.domain.models import SystemDesignTopic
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
# Schema creation (Req 12.1) + no regression on the core tables
# ---------------------------------------------------------------------------


def test_apply_schema_creates_system_design_topics_table() -> None:
    conn = _connect()
    assert "system_design_topics" in _table_names(conn)


def test_core_tables_still_created_alongside_optional_table() -> None:
    # Adding the additive table must not drop the core schema (no regression).
    conn = _connect()
    assert {"problems", "review_events", "system_design_topics"} <= _table_names(conn)


def test_apply_schema_is_idempotent_with_optional_table() -> None:
    conn = _connect()
    # Re-applying must not raise (every statement uses IF NOT EXISTS) ...
    apply_schema(conn)
    apply_schema(conn)
    # ... and the table is still present exactly once.
    (count,) = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master "
        "WHERE type = 'table' AND name = 'system_design_topics'"
    ).fetchone()
    assert count == 1


# ---------------------------------------------------------------------------
# Confidence default (Req 12.1) and range CHECK (Req 12.3)
# ---------------------------------------------------------------------------


def test_topic_inserts_with_default_confidence_zero() -> None:
    conn = _connect()
    # Omit confidence entirely so the column DEFAULT applies.
    conn.execute("INSERT INTO system_design_topics (name) VALUES (?)", ("Caching",))
    row = conn.execute(
        "SELECT name, confidence FROM system_design_topics"
    ).fetchone()
    assert row == ("Caching", 0)


@pytest.mark.parametrize("confidence", [0, 1, 2, 3, 4, 5])
def test_check_accepts_in_range_confidence(confidence: int) -> None:
    conn = _connect()
    conn.execute(
        "INSERT INTO system_design_topics (name, confidence) VALUES (?, ?)",
        (f"Topic {confidence}", confidence),
    )
    (stored,) = conn.execute(
        "SELECT confidence FROM system_design_topics WHERE name = ?",
        (f"Topic {confidence}",),
    ).fetchone()
    assert stored == confidence


@pytest.mark.parametrize("bad_confidence", [6, -1])
def test_check_rejects_out_of_range_confidence(bad_confidence: int) -> None:
    conn = _connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO system_design_topics (name, confidence) VALUES (?, ?)",
            ("Sharding", bad_confidence),
        )


# ---------------------------------------------------------------------------
# Domain model (Req 12.1, 12.3)
# ---------------------------------------------------------------------------


def test_system_design_topic_model_defaults_confidence_to_zero() -> None:
    topic = SystemDesignTopic(id=None, name="Load Balancing")
    assert topic.confidence == 0
    assert topic.name == "Load Balancing"
    assert topic.id is None


def test_system_design_topic_model_accepts_explicit_confidence() -> None:
    topic = SystemDesignTopic(id=1, name="Consistent Hashing", confidence=4)
    assert topic.confidence == 4
