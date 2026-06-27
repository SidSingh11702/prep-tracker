"""SQLite schema (DDL).

``CREATE TABLE IF NOT EXISTS`` statements and indexes for the ``problems`` and
``review_events`` tables, so the schema is created on first connect
(Requirement 7.2).

This module is intentionally narrow: it holds the schema DDL only. The
``DataStore`` (Task 6.2) owns the connection and the CRUD / serialization logic,
and calls :func:`apply_schema` once on first connect. Because every statement
uses ``IF NOT EXISTS``, applying the schema repeatedly is safe and idempotent.

Notes for the store:

* ``review_events.problem_id`` references ``problems(id)``. SQLite does **not**
  enforce foreign keys unless ``PRAGMA foreign_keys = ON`` is set per
  connection, so enabling enforcement is the store's connection responsibility,
  not the schema's.
* The ``CHECK`` constraints reference the enum member names exactly
  (``RecallRating``/``Difficulty``/``Status`` in ``domain.models``), which is the
  same name-based form the store serializes to (Req 7.6).

Implemented in Task 6.1 of the implementation plan.
_Requirements: 7.2_
"""

from __future__ import annotations

import sqlite3

__all__ = [
    "SCHEMA_SQL",
    "apply_schema",
]


# ---------------------------------------------------------------------------
# DDL statements (one logical statement per constant, mirroring design.md).
#
# CHECK constraints pin the enum columns to their allowed member names and
# enforce the scheduling floors (interval_days >= 1, repetition_count >= 0).
# ---------------------------------------------------------------------------

CREATE_PROBLEMS_TABLE = """
CREATE TABLE IF NOT EXISTS problems (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    title              TEXT    NOT NULL,
    url                TEXT    NOT NULL DEFAULT '',
    difficulty         TEXT    NOT NULL CHECK (difficulty IN ('Easy','Medium','Hard')),
    pattern            TEXT    NOT NULL DEFAULT '',
    company            TEXT    NOT NULL DEFAULT '',
    notes              TEXT    NOT NULL DEFAULT '',
    time_taken_minutes INTEGER,                       -- NULL when unset
    status             TEXT    NOT NULL CHECK (status IN ('Solved','Needs_Work','Failed')),
    most_recent_rating TEXT    NOT NULL CHECK (most_recent_rating IN ('Again','Hard','Good','Easy')),
    ease_factor        REAL    NOT NULL,              -- compared at 2 dp on round-trip (Req 7.7)
    interval_days      INTEGER NOT NULL CHECK (interval_days >= 1),
    repetition_count   INTEGER NOT NULL CHECK (repetition_count >= 0),
    next_review_date   TEXT    NOT NULL,              -- ISO 'YYYY-MM-DD' (local)
    created_date       TEXT    NOT NULL,              -- ISO 'YYYY-MM-DD' (local)
    last_reviewed_at   TEXT                           -- ISO 'YYYY-MM-DDTHH:MM:SS' or NULL
);
"""

CREATE_REVIEW_EVENTS_TABLE = """
CREATE TABLE IF NOT EXISTS review_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id  INTEGER NOT NULL REFERENCES problems(id),
    reviewed_at TEXT    NOT NULL,                     -- ISO to 1-second precision
    rating      TEXT    NOT NULL CHECK (rating IN ('Again','Hard','Good','Easy'))
);
"""

CREATE_PROBLEMS_NEXT_REVIEW_INDEX = """
CREATE INDEX IF NOT EXISTS idx_problems_next_review ON problems(next_review_date);
"""

CREATE_REVIEW_EVENTS_PROBLEM_INDEX = """
CREATE INDEX IF NOT EXISTS idx_review_events_problem ON review_events(problem_id);
"""


# ---------------------------------------------------------------------------
# Optional-module additive tables (built with Requirements 12-18).
#
# These do NOT modify the core ``problems`` / ``review_events`` DDL above. They
# are appended to ``SCHEMA_SQL`` so ``apply_schema`` creates them on first
# connect, and (like every statement here) use ``IF NOT EXISTS`` to stay
# idempotent.
# ---------------------------------------------------------------------------

# Req 12 (System-Design Topic Checklist): one row per topic with a confidence
# rating that defaults to 0 (Req 12.1) and is constrained to a whole number in
# the inclusive range 0-5 (Req 12.3) by the CHECK. ``AUTOINCREMENT`` matches the
# id convention of the core tables (the design sketch omits it).
CREATE_SYSTEM_DESIGN_TOPICS_TABLE = """
CREATE TABLE IF NOT EXISTS system_design_topics (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    confidence INTEGER NOT NULL DEFAULT 0 CHECK (confidence BETWEEN 0 AND 5)
);
"""

# Req 13 (STAR Story Bank): one row per behavioral story, tagged by competency.
# Both ``title`` and ``competency`` are required (Req 13.1, enforced by NOT NULL);
# title/competency-tag validation and case-insensitive querying live in the STAR
# story service (Task 16.2), not the schema. ``AUTOINCREMENT`` matches the id
# convention of the core tables (the design sketch omits it).
CREATE_STAR_STORIES_TABLE = """
CREATE TABLE IF NOT EXISTS star_stories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT    NOT NULL,
    competency TEXT    NOT NULL
);
"""

# Req 18 (Time-Tracking Import): one row per imported study session. Each row
# carries the session's calendar date and its duration in whole minutes (Req
# 18.1). The CHECK constrains ``duration_minutes`` to the inclusive 0-1440 range
# so a session cannot exceed a single day and a zero-duration session is allowed
# (Req 18.1, 18.4). ``source_key`` is a UNIQUE dedupe key so re-importing the
# same session records no duplicate (Req 18.5); it is nullable, and SQLite treats
# NULLs as distinct under UNIQUE, so keyless rows never collide. ``AUTOINCREMENT``
# matches the id convention of the core tables (the design sketch omits it).
CREATE_IMPORTED_SESSIONS_TABLE = """
CREATE TABLE IF NOT EXISTS imported_sessions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    session_date     TEXT    NOT NULL,                 -- ISO 'YYYY-MM-DD' (local)
    duration_minutes INTEGER NOT NULL CHECK (duration_minutes BETWEEN 0 AND 1440),
    source_key       TEXT    UNIQUE                    -- dedupes re-imports (Req 18.5)
);
"""


# Full schema as a single script, suitable for ``Connection.executescript``.
SCHEMA_SQL = "\n".join(
    statement.strip()
    for statement in (
        CREATE_PROBLEMS_TABLE,
        CREATE_REVIEW_EVENTS_TABLE,
        CREATE_PROBLEMS_NEXT_REVIEW_INDEX,
        CREATE_REVIEW_EVENTS_PROBLEM_INDEX,
        # Optional additive tables (Req 12-18):
        CREATE_SYSTEM_DESIGN_TOPICS_TABLE,
        CREATE_STAR_STORIES_TABLE,
        CREATE_IMPORTED_SESSIONS_TABLE,
    )
)


def apply_schema(conn: sqlite3.Connection) -> None:
    """Create the tables and indexes if they do not already exist.

    Executes the full :data:`SCHEMA_SQL` script on ``conn``. Every statement
    uses ``IF NOT EXISTS``, so this is idempotent and safe to call on every
    connect. The script runs inside the caller's transaction context via
    :meth:`sqlite3.Connection.executescript`; the store decides when to commit
    and whether to enable foreign-key enforcement.
    """

    conn.executescript(SCHEMA_SQL)
