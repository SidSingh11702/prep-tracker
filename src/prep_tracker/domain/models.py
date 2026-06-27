"""Domain models: enums and dataclasses.

Defines ``RecallRating``, ``Difficulty`` and ``Status`` enums plus the
``Submission``, ``EditFields``, ``ProblemRecord``, ``ScheduleState`` and
``ReviewEvent`` dataclasses described in design.md.

This is a pure module: it declares data shapes only and performs no I/O. The
enums carry string values equal to their member names so the persistence layer
can serialize them by name cleanly (Req 7.6, and the SQLite ``CHECK``
constraints in the schema reference exactly these strings).

Implemented in Task 1.2 of the implementation plan.
_Requirements: 1.2, 1.6_
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum

__all__ = [
    "RecallRating",
    "Difficulty",
    "Status",
    "Submission",
    "EditFields",
    "ProblemRecord",
    "ScheduleState",
    "ReviewEvent",
    "SystemDesignTopic",
    "StarStory",
    "ImportedSession",
]


# ---------------------------------------------------------------------------
# Enumerations
#
# Each member's value equals its name so the value serializes by name with no
# extra mapping. ``(str, Enum)`` keeps the members comparable to their string
# form, which the persistence layer's name-based serialization relies on.
# ---------------------------------------------------------------------------


class RecallRating(str, Enum):
    """How a problem attempt or review went; the input to the SRS_Engine."""

    Again = "Again"  # failed -> Status.Failed
    Hard = "Hard"  # solved with significant struggle -> Status.Needs_Work
    Good = "Good"  # solved with effort -> Status.Solved
    Easy = "Easy"  # solved quickly and confidently -> Status.Solved


class Difficulty(str, Enum):
    """The intrinsic difficulty label of a problem (distinct from RecallRating)."""

    Easy = "Easy"
    Medium = "Medium"
    Hard = "Hard"


class Status(str, Enum):
    """Summary of the most recent outcome, derived from the most recent rating."""

    Solved = "Solved"
    Needs_Work = "Needs_Work"
    Failed = "Failed"


# ---------------------------------------------------------------------------
# Input DTOs
# ---------------------------------------------------------------------------


@dataclass
class Submission:
    """Input to ``ProblemLogger.create`` (Req 1).

    ``title`` and ``rating`` are required; ``difficulty`` is validated against
    the allowed set (Req 1.4). Omitted optional text fields default to the empty
    string and ``time_taken_minutes`` stays unset (``None``) per Req 1.6.
    """

    title: str
    rating: RecallRating  # required (Req 1.5)
    difficulty: Difficulty | None  # validated (Req 1.4)
    url: str = ""
    pattern: str = ""
    company: str = ""
    notes: str = ""
    time_taken_minutes: int | None = None  # unset stays unset (Req 1.6)


@dataclass
class EditFields:
    """Input to ``ProblemLogger.edit`` (Req 2).

    Scheduling fields are intentionally excluded: an edit never touches Status,
    Ease_Factor, Interval, Repetition_Count or Next_Review_Date (Req 2.3). A
    field left as ``None`` means "leave this attribute unchanged".
    """

    title: str | None = None
    url: str | None = None
    difficulty: Difficulty | None = None
    pattern: str | None = None
    company: str | None = None
    notes: str | None = None
    time_taken_minutes: int | None = None


# ---------------------------------------------------------------------------
# Core entity
# ---------------------------------------------------------------------------


@dataclass
class ProblemRecord:
    """A stored problem: metadata, derived status, scheduling, and timeline.

    ``most_recent_rating`` is stored explicitly because Status collapses Good and
    Easy into Solved, but pattern-confidence (Req 8.2) must tell them apart
    (67 vs 100). ``status`` is kept as a stored value that always equals
    ``derive_status(most_recent_rating)`` (Req 1.9, 5.2).
    """

    id: int | None  # assigned by the store

    # --- metadata (Req 1.2) ---
    title: str  # 1..200 chars
    url: str  # "" when omitted (Req 1.6)
    difficulty: Difficulty
    pattern: str  # "" when omitted
    company: str  # "" when omitted
    notes: str  # "" when omitted
    time_taken_minutes: int | None  # None when omitted (Req 1.6)

    # --- derived ---
    status: Status  # = derive_status(most_recent_rating)
    most_recent_rating: RecallRating

    # --- scheduling (Req 1.7, 1.8, 3) ---
    ease_factor: Decimal  # 2 dp; default 2.5; floor 1.3
    interval_days: int  # >= 1
    repetition_count: int  # >= 0
    next_review_date: date

    # --- timeline ---
    created_date: date  # local date logged (drives volume/streak)
    last_reviewed_at: datetime | None  # None until first review action


# ---------------------------------------------------------------------------
# Scheduling state (consumed/produced by the SRS_Engine, Task 2.1)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScheduleState:
    """The spaced-repetition fields the SRS_Engine reads and returns.

    Frozen because ``schedule()`` is a pure function that returns a new state
    rather than mutating the prior one.
    """

    ease_factor: Decimal  # quantized to 2 dp; default 2.5, floor 1.3
    interval_days: int  # >= 1
    repetition_count: int  # >= 0; consecutive non-Again successes
    next_review_date: date


# ---------------------------------------------------------------------------
# Review event (timeline support for the study streak and audit trail)
# ---------------------------------------------------------------------------


@dataclass
class ReviewEvent:
    """One recorded review action, persisted to the ``review_events`` table."""

    id: int | None
    problem_id: int
    reviewed_at: datetime  # 1-second precision
    rating: RecallRating


# ---------------------------------------------------------------------------
# Optional-module models (built with Requirements 12-18)
#
# Additive only: these depend on the core models, never the reverse, mirroring
# the additive optional tables in ``persistence/schema.py``.
# ---------------------------------------------------------------------------


@dataclass
class SystemDesignTopic:
    """A system-design checklist topic (Req 12), persisted to ``system_design_topics``.

    ``confidence`` is a whole number constrained to the inclusive range 0-5
    (Req 12.3) and defaults to 0, meaning "no confidence" (Req 12.1). Range and
    duplicate-name validation live in the topic service (Task 15.2); this model
    declares the data shape only.
    """

    id: int | None  # assigned by the store
    name: str
    confidence: int = 0  # 0..5, default 0 (Req 12.1, 12.3)


@dataclass
class StarStory:
    """A behavioral STAR story tagged by competency (Req 13), persisted to ``star_stories``.

    Both ``title`` and ``competency`` are required (Req 13.1); the persistence
    schema enforces this with NOT NULL. Title/competency-tag validation,
    case-insensitive querying (Req 13.2), and behavioral-gap detection (Req 13.3)
    live in the STAR story service (Task 16.2); this model declares the data
    shape only.
    """

    id: int | None  # assigned by the store
    title: str
    competency: str


@dataclass
class ImportedSession:
    """A study session imported from the external time-tracking source (Req 18).

    Persisted to ``imported_sessions``. ``session_date`` is the calendar date of
    the session and ``duration_minutes`` is its length as a whole number of
    minutes in the inclusive range 0-1440, where a zero-duration session is valid
    (Req 18.1, 18.4). ``source_key`` is an optional unique dedupe key so that
    re-importing already-imported data records no duplicate (Req 18.5); ``None``
    means the session carries no dedupe key. Date/duration validation and
    idempotent re-import live in the import service (Task 21.2); this model
    declares the data shape only.
    """

    id: int | None  # assigned by the store
    session_date: date  # the calendar date of the session
    duration_minutes: int  # 0..1440
    source_key: str | None = None  # unique dedupe key; None allowed
