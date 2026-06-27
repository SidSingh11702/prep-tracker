"""Data_Store: the SQLite persistence adapter.

Takes the fixed database path, creates the file and schema if absent, and
implements ``insert``, ``update``, ``get``, ``load_all``,
``append_review_event`` and ``activity_dates`` with the round-trip contract and
transactional writes described in design.md (Requirement 7).

Connection management: a short-lived ``sqlite3`` connection is opened per
operation (connect, do work, commit/close). This avoids cross-thread issues,
makes the "reopen and reload" behaviour trivial, and keeps each write in its own
transaction. Foreign-key enforcement is enabled per connection so a review event
referencing a missing problem fails loudly (Req 7.5).

Serialization follows the round-trip contract (Req 7.6-7.8):

* Enums serialize to their member name (``(str, Enum)`` with ``value == name``);
  reconstructed via ``Difficulty(value)`` / ``Status(value)`` / ``RecallRating(value)``.
* ``time_taken_minutes`` and ``last_reviewed_at`` are nullable (``INTEGER``/``TEXT``
  or ``NULL``).
* ``interval_days``/``repetition_count`` are ``INTEGER`` with exact equality.
* ``ease_factor`` is stored as ``REAL`` (``float``) and reconstructed as a 2-dp
  ``Decimal`` via ``quantize_ease(Decimal(str(value)))`` to avoid binary-float
  drift; the round-trip equality is defined at 2-dp precision (Req 7.7).
* dates serialize as ISO ``YYYY-MM-DD`` text; ``last_reviewed_at`` serializes as
  ISO text to 1-second precision (microseconds dropped on write).

Writes run inside a single transaction and commit before reporting success
(Req 7.3); a failed write raises :class:`StoreWriteError` and leaves the last
committed state intact (Req 7.5). ``load_all`` raises :class:`StoreLoadError`
when the file is unreadable or is not a valid database (Req 7.9).

Implemented in Task 6.2 of the implementation plan.
_Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9_
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from prep_tracker.domain.models import (
    Difficulty,
    ImportedSession,
    ProblemRecord,
    RecallRating,
    StarStory,
    Status,
    SystemDesignTopic,
)
from prep_tracker.domain.rounding import quantize_ease
from prep_tracker.persistence.schema import apply_schema

__all__ = [
    "DataStore",
    "StoreWriteError",
    "StoreLoadError",
]


class StoreWriteError(Exception):
    """Raised when a write to the SQLite database fails (Req 7.5).

    The last successfully persisted state is retained: writes commit only on
    success, so a failure leaves the database at its prior committed state.
    """


class StoreLoadError(Exception):
    """Raised when problems cannot be loaded because the database file is
    unreadable or is not a valid SQLite database (Req 7.9)."""


# Columns of the ``problems`` table excluding the autoincrement ``id``, in the
# order used by INSERT/UPDATE/SELECT so serialization stays consistent.
_PROBLEM_COLUMNS: tuple[str, ...] = (
    "title",
    "url",
    "difficulty",
    "pattern",
    "company",
    "notes",
    "time_taken_minutes",
    "status",
    "most_recent_rating",
    "ease_factor",
    "interval_days",
    "repetition_count",
    "next_review_date",
    "created_date",
    "last_reviewed_at",
)

_INSERT_PROBLEM_SQL = (
    f"INSERT INTO problems ({', '.join(_PROBLEM_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in _PROBLEM_COLUMNS)})"
)

_UPDATE_PROBLEM_SQL = (
    f"UPDATE problems SET {', '.join(f'{col} = ?' for col in _PROBLEM_COLUMNS)} "
    f"WHERE id = ?"
)

_SELECT_PROBLEM_SQL = f"SELECT id, {', '.join(_PROBLEM_COLUMNS)} FROM problems"

_INSERT_REVIEW_EVENT_SQL = (
    "INSERT INTO review_events (problem_id, reviewed_at, rating) VALUES (?, ?, ?)"
)


# ---------------------------------------------------------------------------
# Optional: system-design topics (Req 12).
#
# Additive only -- these mirror the additive ``system_design_topics`` table in
# ``schema.py`` and do not touch the core problem/review-event SQL above. The
# ``id`` is autoincremented by SQLite, so it is excluded from the insert column
# list (as with problems).
# ---------------------------------------------------------------------------

_TOPIC_COLUMNS: tuple[str, ...] = ("name", "confidence")

_INSERT_TOPIC_SQL = (
    f"INSERT INTO system_design_topics ({', '.join(_TOPIC_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in _TOPIC_COLUMNS)})"
)

_SELECT_TOPIC_SQL = f"SELECT id, {', '.join(_TOPIC_COLUMNS)} FROM system_design_topics"

_UPDATE_TOPIC_CONFIDENCE_SQL = (
    "UPDATE system_design_topics SET confidence = ? WHERE id = ?"
)


# ---------------------------------------------------------------------------
# Optional: STAR stories (Req 13).
#
# Additive only -- these mirror the additive ``star_stories`` table in
# ``schema.py`` and do not touch the core problem/review-event SQL above. As
# with problems and topics, the autoincremented ``id`` is excluded from the
# insert column list. Both ``title`` and ``competency`` are required (NOT NULL
# in the schema, Req 13.1); presence validation lives in the STAR story service
# so a missing value surfaces as a Result error (Req 13.4, 13.5) rather than a
# raised write failure.
# ---------------------------------------------------------------------------

_STAR_STORY_COLUMNS: tuple[str, ...] = ("title", "competency")

_INSERT_STAR_STORY_SQL = (
    f"INSERT INTO star_stories ({', '.join(_STAR_STORY_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in _STAR_STORY_COLUMNS)})"
)

_SELECT_STAR_STORY_SQL = (
    f"SELECT id, {', '.join(_STAR_STORY_COLUMNS)} FROM star_stories"
)


# ---------------------------------------------------------------------------
# Optional: imported time-tracking sessions (Req 18).
#
# Additive only -- these mirror the additive ``imported_sessions`` table in
# ``schema.py`` and do not touch the core problem/review-event SQL above. As
# with problems, topics, and stories, the autoincremented ``id`` is excluded
# from the insert column list. ``source_key`` is a UNIQUE dedupe key (Req 18.5);
# the import service pre-checks ``existing_source_keys`` and skips matches so a
# re-import records no duplicate, rather than relying on the UNIQUE constraint
# to raise. Date/duration validation lives in the import service so a bad entry
# surfaces as a Result/validation error (Req 18.4) rather than a raised write
# failure; the table's ``CHECK (duration_minutes BETWEEN 0 AND 1440)`` is a
# backstop.
# ---------------------------------------------------------------------------

_SESSION_COLUMNS: tuple[str, ...] = ("session_date", "duration_minutes", "source_key")

_INSERT_SESSION_SQL = (
    f"INSERT INTO imported_sessions ({', '.join(_SESSION_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in _SESSION_COLUMNS)})"
)

_SELECT_SESSION_SQL = (
    f"SELECT id, {', '.join(_SESSION_COLUMNS)} FROM imported_sessions"
)


class DataStore:
    """SQLite-backed persistence for :class:`ProblemRecord` and review events."""

    def __init__(self, db_path: Path) -> None:
        """Store the fixed path and ensure the file + schema exist (Req 7.1, 7.2).

        The parent directory is created if needed, then a connection is opened
        and the schema applied so a fresh database file is created with its
        tables on first use. If a file already exists but is not a valid SQLite
        database, schema application fails; that condition is intentionally not
        raised here so it surfaces as a typed :class:`StoreLoadError` on
        ``load_all`` (Req 7.9) or :class:`StoreWriteError` on a write (Req 7.5),
        rather than failing construction.
        """

        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            conn = self._connect()
            try:
                apply_schema(conn)
                conn.commit()
            finally:
                conn.close()
        except sqlite3.DatabaseError:
            # Existing file is not a valid database (or is read-only). Defer the
            # typed error to the operation that actually touches the data.
            pass

    @property
    def db_path(self) -> Path:
        """The fixed database path (Req 7.1)."""

        return self._db_path

    # -- connection -------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        """Open a connection with row access by name and FK enforcement on."""

        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    # -- writes -----------------------------------------------------------

    def insert(self, record: ProblemRecord) -> ProblemRecord:
        """Persist a new problem and return a copy with its assigned ``id``.

        The INSERT is committed before returning success (Req 7.3). On failure a
        :class:`StoreWriteError` is raised and nothing is committed (Req 7.5).
        """

        try:
            conn = self._connect()
            try:
                cursor = conn.execute(_INSERT_PROBLEM_SQL, self._to_problem_params(record))
                conn.commit()
                new_id = cursor.lastrowid
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise StoreWriteError(
                f"Failed to insert problem into {self._db_path}: {exc}"
            ) from exc
        return replace(record, id=new_id)

    def update(self, record: ProblemRecord) -> None:
        """Persist changes to an existing problem (Req 7.3).

        Commits before returning success; raises :class:`StoreWriteError` on
        failure, leaving the last committed state intact (Req 7.5).
        """

        try:
            conn = self._connect()
            try:
                conn.execute(
                    _UPDATE_PROBLEM_SQL,
                    (*self._to_problem_params(record), record.id),
                )
                conn.commit()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise StoreWriteError(
                f"Failed to update problem {record.id} in {self._db_path}: {exc}"
            ) from exc

    def append_review_event(
        self, problem_id: int, reviewed_at: datetime, rating: RecallRating
    ) -> None:
        """Append a review event (Req 5.4 timeline; supports the study streak).

        ``reviewed_at`` is stored to 1-second precision. Commits before
        returning; raises :class:`StoreWriteError` on failure (e.g. a missing
        ``problem_id`` violates the foreign key) without committing (Req 7.5).
        """

        try:
            conn = self._connect()
            try:
                conn.execute(
                    _INSERT_REVIEW_EVENT_SQL,
                    (
                        problem_id,
                        reviewed_at.replace(microsecond=0).isoformat(),
                        rating.value,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise StoreWriteError(
                f"Failed to append review event for problem {problem_id} "
                f"in {self._db_path}: {exc}"
            ) from exc

    # -- reads ------------------------------------------------------------

    def get(self, problem_id: int) -> ProblemRecord | None:
        """Return the problem with ``problem_id`` or ``None`` if absent.

        Raises :class:`StoreLoadError` if the database cannot be read (Req 7.9).
        """

        try:
            conn = self._connect()
            try:
                row = conn.execute(
                    f"{_SELECT_PROBLEM_SQL} WHERE id = ?", (problem_id,)
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise StoreLoadError(
                f"Could not read problem {problem_id} from {self._db_path}: {exc}"
            ) from exc
        return None if row is None else self._from_problem_row(row)

    def load_all(self) -> list[ProblemRecord]:
        """Load all persisted problems, ordered by ``id`` (Req 7.4).

        Raises :class:`StoreLoadError` if the file is unreadable or not a valid
        database (Req 7.9).
        """

        try:
            conn = self._connect()
            try:
                rows = conn.execute(f"{_SELECT_PROBLEM_SQL} ORDER BY id").fetchall()
                return [self._from_problem_row(row) for row in rows]
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise StoreLoadError(
                f"Could not load problems from {self._db_path}: {exc}"
            ) from exc

    def activity_dates(self) -> set[date]:
        """Return the set of dates with activity (Req 10.3).

        The union of every problem's ``created_date`` and the calendar date of
        every review event's ``reviewed_at``. Raises :class:`StoreLoadError` if
        the database cannot be read (Req 7.9).
        """

        try:
            conn = self._connect()
            try:
                created_rows = conn.execute(
                    "SELECT created_date FROM problems"
                ).fetchall()
                reviewed_rows = conn.execute(
                    "SELECT reviewed_at FROM review_events"
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise StoreLoadError(
                f"Could not read activity dates from {self._db_path}: {exc}"
            ) from exc

        dates: set[date] = set()
        for row in created_rows:
            dates.add(date.fromisoformat(row["created_date"]))
        for row in reviewed_rows:
            dates.add(datetime.fromisoformat(row["reviewed_at"]).date())
        return dates

    # -- serialization ----------------------------------------------------

    @staticmethod
    def _to_problem_params(record: ProblemRecord) -> tuple[object, ...]:
        """Serialize a record to the bound parameters for ``_PROBLEM_COLUMNS``."""

        last_reviewed_at = (
            None
            if record.last_reviewed_at is None
            else record.last_reviewed_at.replace(microsecond=0).isoformat()
        )
        return (
            record.title,
            record.url,
            record.difficulty.value,
            record.pattern,
            record.company,
            record.notes,
            record.time_taken_minutes,
            record.status.value,
            record.most_recent_rating.value,
            float(record.ease_factor),
            record.interval_days,
            record.repetition_count,
            record.next_review_date.isoformat(),
            record.created_date.isoformat(),
            last_reviewed_at,
        )

    @staticmethod
    def _from_problem_row(row: sqlite3.Row) -> ProblemRecord:
        """Reconstruct a :class:`ProblemRecord` from a ``problems`` row."""

        last_reviewed_raw = row["last_reviewed_at"]
        last_reviewed_at = (
            None if last_reviewed_raw is None else datetime.fromisoformat(last_reviewed_raw)
        )
        return ProblemRecord(
            id=row["id"],
            title=row["title"],
            url=row["url"],
            difficulty=Difficulty(row["difficulty"]),
            pattern=row["pattern"],
            company=row["company"],
            notes=row["notes"],
            time_taken_minutes=row["time_taken_minutes"],
            status=Status(row["status"]),
            most_recent_rating=RecallRating(row["most_recent_rating"]),
            ease_factor=quantize_ease(Decimal(str(row["ease_factor"]))),
            interval_days=row["interval_days"],
            repetition_count=row["repetition_count"],
            next_review_date=date.fromisoformat(row["next_review_date"]),
            created_date=date.fromisoformat(row["created_date"]),
            last_reviewed_at=last_reviewed_at,
        )

    # -- optional: system-design topics (Req 12) --------------------------
    #
    # Additive persistence for the system-design checklist. These follow the
    # same conventions as the problem methods above: a short-lived connection
    # per operation, commit-before-success on writes raising
    # :class:`StoreWriteError` on failure (Req 7.5 semantics, last committed
    # state intact), and :class:`StoreLoadError` on an unreadable/invalid
    # database for reads (Req 7.9 semantics). The CHECK constraint on the table
    # enforces ``confidence BETWEEN 0 AND 5`` at the DB level, but the topic
    # service validates first and returns a Result error so Req 12.7 surfaces as
    # a validation error rather than a raised write failure.

    def insert_topic(self, topic: SystemDesignTopic) -> SystemDesignTopic:
        """Persist a new system-design topic and return it with its ``id`` (Req 12.1).

        The INSERT is committed before returning success. On failure a
        :class:`StoreWriteError` is raised and nothing is committed.

        Args:
            topic: The topic to insert; its ``id`` is ignored (assigned by the
                store) and ``confidence`` is stored as given (the service has
                already validated it is a whole number in 0-5).

        Returns:
            A copy of ``topic`` carrying the database-assigned ``id``.

        Raises:
            StoreWriteError: If the insert fails; the last committed state is
                left intact.
        """

        try:
            conn = self._connect()
            try:
                cursor = conn.execute(
                    _INSERT_TOPIC_SQL, (topic.name, topic.confidence)
                )
                conn.commit()
                new_id = cursor.lastrowid
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise StoreWriteError(
                f"Failed to insert system-design topic into {self._db_path}: {exc}"
            ) from exc
        return replace(topic, id=new_id)

    def list_topics(self) -> list[SystemDesignTopic]:
        """Load all system-design topics, ordered by ``id`` (Req 12.4).

        Display ordering (e.g. by name) is the topic service's concern; the
        store returns rows in stable insertion order, mirroring ``load_all``.

        Raises:
            StoreLoadError: If the database is unreadable or not a valid
                database (Req 7.9 semantics).
        """

        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"{_SELECT_TOPIC_SQL} ORDER BY id"
                ).fetchall()
                return [self._from_topic_row(row) for row in rows]
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise StoreLoadError(
                f"Could not load system-design topics from {self._db_path}: {exc}"
            ) from exc

    def get_topic(self, topic_id: int) -> SystemDesignTopic | None:
        """Return the topic with ``topic_id`` or ``None`` if absent.

        Raises:
            StoreLoadError: If the database cannot be read (Req 7.9 semantics).
        """

        try:
            conn = self._connect()
            try:
                row = conn.execute(
                    f"{_SELECT_TOPIC_SQL} WHERE id = ?", (topic_id,)
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise StoreLoadError(
                f"Could not read system-design topic {topic_id} "
                f"from {self._db_path}: {exc}"
            ) from exc
        return None if row is None else self._from_topic_row(row)

    def update_topic_confidence(self, topic_id: int, confidence: int) -> None:
        """Persist a new confidence value for an existing topic (Req 12.2).

        Commits before returning success; raises :class:`StoreWriteError` on
        failure, leaving the last committed state intact. ``confidence`` is
        assumed already validated by the service as a whole number in 0-5.

        Raises:
            StoreWriteError: If the update fails.
        """

        try:
            conn = self._connect()
            try:
                conn.execute(_UPDATE_TOPIC_CONFIDENCE_SQL, (confidence, topic_id))
                conn.commit()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise StoreWriteError(
                f"Failed to update confidence for system-design topic {topic_id} "
                f"in {self._db_path}: {exc}"
            ) from exc

    @staticmethod
    def _from_topic_row(row: sqlite3.Row) -> SystemDesignTopic:
        """Reconstruct a :class:`SystemDesignTopic` from a ``system_design_topics`` row."""

        return SystemDesignTopic(
            id=row["id"],
            name=row["name"],
            confidence=row["confidence"],
        )

    # -- optional: STAR stories (Req 13) ----------------------------------
    #
    # Additive persistence for the STAR story bank. These follow the same
    # conventions as the problem and topic methods above: a short-lived
    # connection per operation, commit-before-success on writes raising
    # :class:`StoreWriteError` on failure (Req 7.5 semantics, last committed
    # state intact), and :class:`StoreLoadError` on an unreadable/invalid
    # database for reads (Req 7.9 semantics). Both columns are NOT NULL in the
    # schema (Req 13.1); the STAR story service validates title/competency
    # presence first and returns a Result error, so those rejections never reach
    # the database as a raised write failure (Req 13.4, 13.5).

    def insert_star_story(self, story: StarStory) -> StarStory:
        """Persist a new STAR story and return it with its ``id`` (Req 13.1).

        The INSERT is committed before returning success. On failure a
        :class:`StoreWriteError` is raised and nothing is committed.

        Args:
            story: The story to insert; its ``id`` is ignored (assigned by the
                store). ``title`` and ``competency`` are stored as given (the
                service has already validated both are present and non-blank).

        Returns:
            A copy of ``story`` carrying the database-assigned ``id``.

        Raises:
            StoreWriteError: If the insert fails; the last committed state is
                left intact.
        """

        try:
            conn = self._connect()
            try:
                cursor = conn.execute(
                    _INSERT_STAR_STORY_SQL, (story.title, story.competency)
                )
                conn.commit()
                new_id = cursor.lastrowid
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise StoreWriteError(
                f"Failed to insert STAR story into {self._db_path}: {exc}"
            ) from exc
        return replace(story, id=new_id)

    def list_star_stories(self) -> list[StarStory]:
        """Load all STAR stories, ordered by ``id`` (Req 13.2).

        Competency querying (case-insensitive matching, Req 13.2) and
        behavioral-gap detection (Req 13.3) are the STAR story service's concern;
        the store returns rows in stable insertion order, mirroring ``load_all``
        and ``list_topics``.

        Raises:
            StoreLoadError: If the database is unreadable or not a valid
                database (Req 7.9 semantics).
        """

        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"{_SELECT_STAR_STORY_SQL} ORDER BY id"
                ).fetchall()
                return [self._from_star_story_row(row) for row in rows]
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise StoreLoadError(
                f"Could not load STAR stories from {self._db_path}: {exc}"
            ) from exc

    @staticmethod
    def _from_star_story_row(row: sqlite3.Row) -> StarStory:
        """Reconstruct a :class:`StarStory` from a ``star_stories`` row."""

        return StarStory(
            id=row["id"],
            title=row["title"],
            competency=row["competency"],
        )

    # -- optional: imported time-tracking sessions (Req 18) ---------------
    #
    # Additive persistence for the time-tracking import. These follow the same
    # conventions as the problem, topic, and story methods above: a short-lived
    # connection per operation, commit-before-success on writes raising
    # :class:`StoreWriteError` on failure (Req 7.5 semantics, last committed
    # state intact), and :class:`StoreLoadError` on an unreadable/invalid
    # database for reads (Req 7.9 semantics). Date/duration validation and
    # idempotent re-import live in the import service (Task 21.2); the store
    # persists already-validated sessions and exposes the stored ``source_key``
    # set so the service can dedupe before inserting (Req 18.5).

    def insert_session(self, session: ImportedSession) -> ImportedSession:
        """Persist a new imported session and return it with its ``id`` (Req 18.1).

        The INSERT is committed before returning success. On failure a
        :class:`StoreWriteError` is raised and nothing is committed.

        Args:
            session: The session to insert; its ``id`` is ignored (assigned by
                the store). ``session_date``/``duration_minutes`` are stored as
                given (the import service has already validated the date is a
                real calendar date and the duration is a whole number in 0-1440),
                and ``source_key`` is stored verbatim (``None`` allowed).

        Returns:
            A copy of ``session`` carrying the database-assigned ``id``.

        Raises:
            StoreWriteError: If the insert fails (for example a ``source_key``
                that violates the UNIQUE constraint); the last committed state is
                left intact.
        """

        try:
            conn = self._connect()
            try:
                cursor = conn.execute(
                    _INSERT_SESSION_SQL,
                    (
                        session.session_date.isoformat(),
                        session.duration_minutes,
                        session.source_key,
                    ),
                )
                conn.commit()
                new_id = cursor.lastrowid
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise StoreWriteError(
                f"Failed to insert imported session into {self._db_path}: {exc}"
            ) from exc
        return replace(session, id=new_id)

    def list_sessions(self) -> list[ImportedSession]:
        """Load all imported sessions, ordered by ``id`` (Req 18.1).

        Raises:
            StoreLoadError: If the database is unreadable or not a valid
                database (Req 7.9 semantics).
        """

        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"{_SELECT_SESSION_SQL} ORDER BY id"
                ).fetchall()
                return [self._from_session_row(row) for row in rows]
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise StoreLoadError(
                f"Could not load imported sessions from {self._db_path}: {exc}"
            ) from exc

    def existing_source_keys(self) -> set[str]:
        """Return the non-null ``source_key`` values already stored (Req 18.5).

        The import service loads this set once per import and skips entries whose
        ``source_key`` is already present, so re-importing already-imported data
        records no duplicate. Keyless rows (``source_key IS NULL``) are excluded
        because a missing key cannot dedupe.

        Raises:
            StoreLoadError: If the database cannot be read (Req 7.9 semantics).
        """

        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT source_key FROM imported_sessions "
                    "WHERE source_key IS NOT NULL"
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise StoreLoadError(
                f"Could not read imported-session source keys from "
                f"{self._db_path}: {exc}"
            ) from exc
        return {row["source_key"] for row in rows}

    def session_dates(self) -> set[date]:
        """Return the set of calendar dates carrying an imported session (Req 18.2).

        Every imported session contributes its ``session_date``, regardless of
        ``duration_minutes`` -- a zero-duration session still marks its date as
        active (Req 18.2) -- so this query deliberately does not filter on
        duration. The Dashboard unions this set into the result of
        :meth:`activity_dates` before computing the Study_Streak, so an imported
        session makes its date count toward the streak even when no
        Problem_Record was logged or reviewed that day. Mirrors the
        :meth:`activity_dates` read pattern (per-operation connection,
        :class:`StoreLoadError` on an unreadable database).

        Raises:
            StoreLoadError: If the database cannot be read (Req 7.9 semantics).
        """

        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT session_date FROM imported_sessions"
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise StoreLoadError(
                f"Could not read imported-session dates from {self._db_path}: {exc}"
            ) from exc
        return {date.fromisoformat(row["session_date"]) for row in rows}

    @staticmethod
    def _from_session_row(row: sqlite3.Row) -> ImportedSession:
        """Reconstruct an :class:`ImportedSession` from an ``imported_sessions`` row."""

        return ImportedSession(
            id=row["id"],
            session_date=date.fromisoformat(row["session_date"]),
            duration_minutes=row["duration_minutes"],
            source_key=row["source_key"],
        )
