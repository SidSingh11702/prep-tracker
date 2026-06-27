"""Application wiring / dependency construction (the composition root).

This module is the imperative shell's *composition root*: the single place that
assembles the concrete objects the running program uses. It has two jobs, and
deliberately no business logic of its own:

1. **Construct the object graph.** :func:`build_application` resolves the fixed
   SQLite path (via :func:`prep_tracker.config.default_db_path`), opens one
   :class:`~prep_tracker.persistence.store.DataStore` over it, and constructs the
   four services -- :class:`~prep_tracker.services.problem_logger.ProblemLogger`,
   :class:`~prep_tracker.services.review_queue.ReviewQueue`,
   :class:`~prep_tracker.services.tracker.Tracker` and
   :class:`~prep_tracker.services.dashboard_service.DashboardService` -- over that
   *single shared* store. The result is a cohesive :class:`Application` object.

2. **Read the clock exactly once.** :func:`resolve_clock` reads the system clock
   a single time and returns a :class:`Clock` carrying the current local
   ``today`` / ``now`` / ``tz``. The CLI (``cli.py``, Task 13.2) calls this once
   at startup and threads those values *into* the service calls
   (``ProblemLogger.create(submission, today)``,
   ``ReviewQueue.review(id, rating, now)``,
   ``DashboardService.assemble(today, tz)``), so the pure domain core and the
   services never read the global clock themselves. This is the design's
   "determinism by injection" principle: the clock enters the system here, at
   the edge, and nowhere else.

Fixed-path persistence (Requirement 7.1)
----------------------------------------
:func:`build_application` uses :func:`~prep_tracker.config.default_db_path` by
default, which resolves the same location on every session (honoring
``$PREP_TRACKER_DB`` when set, otherwise the XDG data directory). Because every
session opens the store at that same fixed path, a candidate's history persists
across runs (Req 7.1). A ``db_path`` argument is accepted to override the
location for tests and throwaway databases without touching the real data
directory.

Security note: this is a local, single-user CLI over a local SQLite file -- no
network listener, no remote access and no authentication surface -- so there are
no access-control concerns to address at this boundary.

Implements Task 13.1 of the implementation plan.
_Requirements: 7.1_
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from pathlib import Path

from prep_tracker.config import default_db_path
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.dashboard_service import DashboardService
from prep_tracker.services.problem_logger import ProblemLogger
from prep_tracker.services.review_queue import ReviewQueue
from prep_tracker.services.tracker import Tracker

__all__ = [
    "Clock",
    "Application",
    "resolve_clock",
    "build_application",
]


@dataclass(frozen=True)
class Clock:
    """The current local time, resolved once at the edge of the application.

    The whole point of this value is that the system clock is read a *single*
    time -- in :func:`resolve_clock` -- and the resulting ``today`` / ``now`` /
    ``tz`` are then passed *down* into the services and the pure domain core.
    Nothing below this boundary reads the clock, which keeps every scheduling,
    windowing and streak computation deterministic and reproducible (the
    design's "determinism by injection" principle).

    Attributes:
        today: The current local calendar date. Used as the creation date for a
            new problem (``ProblemLogger.create``), the due cut-off for the
            review queue (``ReviewQueue.due_today``) and the anchor for the
            dashboard's weekly-volume window, study streak and readiness volume
            component. Always equal to ``now.date()`` by construction.
        now: The current local timestamp (naive local time, as returned by
            :meth:`datetime.datetime.now`). Recorded as the review timestamp by
            ``ReviewQueue.review``; stored to one-second precision at the
            persistence boundary.
        tz: The system local time zone, forwarded to the clock-free dashboard
            windowing functions so the local-time-zone contract (Req 10.2) is
            explicit at every call site.
    """

    today: date
    now: datetime
    tz: tzinfo


@dataclass(frozen=True)
class Application:
    """The constructed object graph for one run of the program.

    A cohesive container exposing the single shared
    :class:`~prep_tracker.persistence.store.DataStore` and the four services
    built over it. The CLI holds one of these and dispatches verbs to the
    services, passing the resolved :class:`Clock` values into each call.

    Every service shares the *same* ``store`` instance, so all reads and writes
    go through one connection-managing adapter pointed at one database file.

    Attributes:
        store: The SQLite persistence adapter, opened at the fixed path.
        logger: Creates and edits Problem_Records (Requirements 1, 2).
        review_queue: Builds the due-today queue and performs the review action
            (Requirements 4, 5).
        tracker: Lists and filters Problem_Records (Requirement 6).
        dashboard: Assembles the readiness dashboard (Requirements 8-11).
    """

    store: DataStore
    logger: ProblemLogger
    review_queue: ReviewQueue
    tracker: Tracker
    dashboard: DashboardService


def _local_timezone(reference: datetime) -> tzinfo:
    """Return the system local time zone derived from a single clock reading.

    ``reference`` is the already-read local timestamp; calling
    :meth:`~datetime.datetime.astimezone` on it attaches the system local zone
    (a naive value is presumed to be in local time), so no *second* clock read
    occurs. :meth:`~datetime.datetime.astimezone` always yields an aware
    datetime, so its ``tzinfo`` is never ``None``.
    """
    local = reference.astimezone().tzinfo
    assert local is not None  # noqa: S101 (astimezone() always yields an aware datetime)
    return local


def resolve_clock(tz: tzinfo | None = None) -> Clock:
    """Read the system clock once and return the current local :class:`Clock`.

    The clock is read a single time here (:meth:`datetime.datetime.now`); both
    ``today`` and -- when not supplied -- ``tz`` are derived from that one
    reading, so the three values are mutually consistent (``today`` is exactly
    ``now.date()``) and no part of the system below this call reads the clock
    again.

    Args:
        tz: An explicit time zone to use instead of the system local zone.
            Primarily for tests and reproducible runs; when ``None`` (the
            default) the system local time zone is resolved from ``now``.

    Returns:
        A :class:`Clock` whose ``today`` equals ``now.date()`` and whose ``tz``
        is either the supplied zone or the resolved system local zone.
    """
    now = datetime.now()
    today = now.date()
    resolved_tz = tz if tz is not None else _local_timezone(now)
    return Clock(today=today, now=now, tz=resolved_tz)


def build_application(db_path: Path | None = None) -> Application:
    """Construct the :class:`Application` object graph (the composition root).

    Resolves the database path, opens **one** shared
    :class:`~prep_tracker.persistence.store.DataStore` over it, and constructs
    each of the four services on that single store, returning them bundled as an
    :class:`Application`.

    The store is opened at the fixed path from
    :func:`~prep_tracker.config.default_db_path` unless ``db_path`` overrides it.
    Because the default path is the same on every session (Req 7.1), the
    candidate's history persists across runs; constructing the store also
    creates the database file and schema on first use (Req 7.2).

    No clock is read here -- the services are clock-free and receive ``today`` /
    ``now`` / ``tz`` as call arguments (see :func:`resolve_clock`), so building
    the application graph and resolving the current time are kept as separate
    concerns.

    Args:
        db_path: An explicit database path to open instead of the fixed default.
            Primarily for tests and throwaway databases so they do not touch the
            real data directory; when ``None`` the fixed
            :func:`~prep_tracker.config.default_db_path` is used.

    Returns:
        An :class:`Application` whose four services all share the single
        :class:`~prep_tracker.persistence.store.DataStore` opened here.
    """
    resolved_path = db_path if db_path is not None else default_db_path()
    store = DataStore(resolved_path)
    return Application(
        store=store,
        logger=ProblemLogger(store),
        review_queue=ReviewQueue(store),
        tracker=Tracker(store),
        dashboard=DashboardService(store),
    )
