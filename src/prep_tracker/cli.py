"""Command-line interface (argparse entry point).

A thin dispatcher that maps the verbs ``log``, ``edit``, ``queue``, ``review``,
``list`` and ``dashboard`` to the service layer and renders their results --
including validation errors and empty-state indications -- as plain text. The
CLI is the imperative shell's outermost edge: it parses arguments, resolves the
clock once, builds the :class:`~prep_tracker.app.Application` object graph, and
threads the resolved ``today`` / ``now`` / ``tz`` down into the service calls.
It performs no business logic of its own -- every computation lives in the
services and the pure domain core (see design.md, "functional core, imperative
shell").

Testability
-----------
The per-verb handlers (:func:`cmd_log`, :func:`cmd_edit`, :func:`cmd_queue`,
:func:`cmd_review`, :func:`cmd_list`, :func:`cmd_dashboard`) are plain functions
taking ``(app, clock, args)`` and returning an exit code, and :func:`run`
accepts an already-built :class:`~prep_tracker.app.Application` and
:class:`~prep_tracker.app.Clock` via keyword-only arguments. This lets the
integration tests (Task 13.3) drive the dispatch directly against a temporary
database and a fixed clock -- no subprocess required. :func:`main` simply wires
``sys.argv`` into :func:`run` for the ``prep-tracker`` console-script entry
point declared in ``pyproject.toml``.

Output convention
-----------------
Successful results are written to ``stdout``; validation errors and domain
rejections (not-found, not-due) are written to ``stderr``. A handler returns
``0`` on success and a non-zero code on any rejection, so the process exit code
reflects whether the requested action was applied.

The ``--db PATH`` global option (placed before the verb) overrides the database
location for a run; when omitted, the fixed default path is used (which itself
honors ``$PREP_TRACKER_DB``), so tests and throwaway runs can point at a
temporary file without touching the real data directory.

Security note: this is a local, single-user CLI over a local SQLite file -- no
network listener and no authentication surface -- so there is nothing to guard
at this boundary.

Implements Task 13.2 of the implementation plan.
_Requirements: 1.1, 2.1, 4.1, 5.1, 6.1, 8.1, 9.1, 10.1, 11.1_
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from prep_tracker.app import Application, Clock, build_application, resolve_clock
from prep_tracker.domain.dashboard import Readiness
from prep_tracker.domain.models import (
    Difficulty,
    EditFields,
    RecallRating,
    Status,
    Submission,
)
from prep_tracker.domain.validation import ValidationError
from prep_tracker.services.company_view import CompanyViewService
from prep_tracker.services.problem_logger import NotFoundError
from prep_tracker.services.review_queue import DueView, NotDueError
from prep_tracker.services.star_stories import StarStoryService
from prep_tracker.services.system_design import SystemDesignTopicService
from prep_tracker.services.tracker import Filters
from prep_tracker.services.weakness_report import WeaknessReportService

__all__ = [
    "build_parser",
    "run",
    "main",
    "cmd_log",
    "cmd_edit",
    "cmd_queue",
    "cmd_review",
    "cmd_list",
    "cmd_dashboard",
    "cmd_sd",
    "cmd_star",
    "cmd_company",
    "cmd_weakness",
]

# Choice lists for argparse, taken from the enum member names so the strings the
# user types map straight onto enum members via ``Enum[name]`` (the member names
# equal their values). argparse rejects anything outside these sets before a
# handler runs; the service layer still validates independently for the
# programmatic path (Req 1.5 / 5.6).
_RATING_CHOICES = [member.name for member in RecallRating]
_DIFFICULTY_CHOICES = [member.name for member in Difficulty]
_STATUS_CHOICES = [member.name for member in Status]


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Build the argparse parser with one subcommand per verb.

    Each subparser records its handler via ``set_defaults(func=...)`` so
    :func:`run` can dispatch with ``args.func(app, clock, args)``. The global
    ``--db`` option lives on the top-level parser (so it precedes the verb) and
    overrides the database path for the run.
    """
    parser = argparse.ArgumentParser(
        prog="prep-tracker",
        description=(
            "Local spaced-repetition tracker for technical interview prep."
        ),
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        default=None,
        help=(
            "Path to the SQLite database to use for this run "
            "(overrides the fixed default location)."
        ),
    )

    subparsers = parser.add_subparsers(dest="command", metavar="<command>")

    # --- log -------------------------------------------------------------
    log_parser = subparsers.add_parser(
        "log", help="Log a new problem attempt and schedule its first review."
    )
    log_parser.add_argument("--title", required=True, help="Problem title (1-200 chars).")
    log_parser.add_argument(
        "--rating",
        required=True,
        choices=_RATING_CHOICES,
        help="How the attempt went (the Recall_Rating).",
    )
    log_parser.add_argument(
        "--difficulty",
        required=True,
        choices=_DIFFICULTY_CHOICES,
        help="Intrinsic problem difficulty.",
    )
    log_parser.add_argument("--url", default="", help="Optional problem URL.")
    log_parser.add_argument("--pattern", default="", help="Optional algorithmic pattern.")
    log_parser.add_argument("--company", default="", help="Optional company tag.")
    log_parser.add_argument("--notes", default="", help="Optional free-form notes.")
    log_parser.add_argument(
        "--time",
        type=int,
        default=None,
        dest="time",
        help="Optional time taken in whole minutes.",
    )
    log_parser.set_defaults(func=cmd_log)

    # --- edit ------------------------------------------------------------
    edit_parser = subparsers.add_parser(
        "edit", help="Edit non-scheduling attributes of an existing problem."
    )
    edit_parser.add_argument("id", type=int, help="Id of the problem to edit.")
    edit_parser.add_argument("--title", default=None, help="New title.")
    edit_parser.add_argument("--url", default=None, help="New URL.")
    edit_parser.add_argument(
        "--difficulty",
        default=None,
        choices=_DIFFICULTY_CHOICES,
        help="New problem difficulty.",
    )
    edit_parser.add_argument("--pattern", default=None, help="New pattern.")
    edit_parser.add_argument("--company", default=None, help="New company tag.")
    edit_parser.add_argument("--notes", default=None, help="New notes.")
    edit_parser.add_argument(
        "--time",
        type=int,
        default=None,
        dest="time",
        help="New time taken in whole minutes.",
    )
    edit_parser.set_defaults(func=cmd_edit)

    # --- queue -----------------------------------------------------------
    queue_parser = subparsers.add_parser(
        "queue", help="Show the problems due for review today."
    )
    queue_parser.set_defaults(func=cmd_queue)

    # --- review ----------------------------------------------------------
    review_parser = subparsers.add_parser(
        "review", help="Record a review of a due problem and reschedule it."
    )
    review_parser.add_argument("id", type=int, help="Id of the problem to review.")
    review_parser.add_argument(
        "--rating",
        required=True,
        choices=_RATING_CHOICES,
        help="How the review went (the Recall_Rating).",
    )
    # Optional notes reveal (Req 16). Off by default so the review summary keeps
    # the stored notes hidden (Req 16.1); passing the flag surfaces them after a
    # successful review (Req 16.2 / 16.3). store_true keeps it a no-argument
    # opt-in that layers cleanly onto the existing ``review <id> --rating R``.
    review_parser.add_argument(
        "--reveal-notes",
        action="store_true",
        default=False,
        help="Also reveal the problem's saved notes after reviewing (Req 16.2).",
    )
    review_parser.set_defaults(func=cmd_review)

    # --- list ------------------------------------------------------------
    list_parser = subparsers.add_parser(
        "list", help="List problems, optionally filtered."
    )
    list_parser.add_argument("--pattern", default=None, help="Filter by pattern (case-insensitive).")
    list_parser.add_argument(
        "--difficulty",
        default=None,
        choices=_DIFFICULTY_CHOICES,
        help="Filter by difficulty (exact).",
    )
    list_parser.add_argument("--company", default=None, help="Filter by company (case-insensitive).")
    list_parser.add_argument(
        "--status",
        default=None,
        choices=_STATUS_CHOICES,
        help="Filter by status (exact).",
    )
    list_parser.set_defaults(func=cmd_list)

    # --- dashboard -------------------------------------------------------
    dashboard_parser = subparsers.add_parser(
        "dashboard", help="Show the readiness dashboard."
    )
    dashboard_parser.set_defaults(func=cmd_dashboard)

    # --- sd (system-design checklist, optional Req 12) -------------------
    # A nested set of sub-actions (add / set / list) under one verb. All three
    # dispatch to the single cmd_sd handler, which branches on args.sd_action;
    # set_defaults(func=cmd_sd) on the sd parser also covers the bare ``sd``
    # invocation (args.sd_action is None), which cmd_sd treats as "list".
    sd_parser = subparsers.add_parser(
        "sd",
        help="Track system-design topics and their confidence (optional, Req 12).",
    )
    sd_parser.set_defaults(func=cmd_sd)
    sd_sub = sd_parser.add_subparsers(dest="sd_action", metavar="<action>")

    sd_add = sd_sub.add_parser("add", help="Add a system-design topic by name.")
    sd_add.add_argument(
        "--name",
        required=True,
        help="Topic name (compared ignoring case and surrounding whitespace).",
    )

    sd_set = sd_sub.add_parser(
        "set", help="Set a topic's confidence rating (a whole number 0-5)."
    )
    sd_set.add_argument(
        "--id", type=int, required=True, help="Id of the topic to rate."
    )
    # type=int only; the service validates the 0-5 range and returns the Req 12.7
    # error, so we deliberately do NOT pre-restrict with choices here.
    sd_set.add_argument(
        "--confidence",
        type=int,
        required=True,
        help="New confidence rating (a whole number from 0 to 5; 0 = none).",
    )

    sd_sub.add_parser(
        "list", help="List every system-design topic with its confidence."
    )

    # --- star (STAR story bank, optional Req 13) -------------------------
    # A nested set of sub-actions (add / for / gaps / list) under one verb. All
    # dispatch to the single cmd_star handler, which branches on
    # args.star_action; set_defaults(func=cmd_star) on the star parser also
    # covers the bare ``star`` invocation (args.star_action is None), which
    # cmd_star treats as "list".
    star_parser = subparsers.add_parser(
        "star",
        help=(
            "Store behavioral STAR stories by competency and find gaps "
            "(optional, Req 13)."
        ),
    )
    star_parser.set_defaults(func=cmd_star)
    star_sub = star_parser.add_subparsers(dest="star_action", metavar="<action>")

    star_add = star_sub.add_parser(
        "add", help="Add a STAR story with a title and a competency tag."
    )
    star_add.add_argument(
        "--title", required=True, help="Story title (required)."
    )
    star_add.add_argument(
        "--competency",
        required=True,
        help="Competency tag the story demonstrates (required).",
    )

    star_for = star_sub.add_parser(
        "for",
        help="Show every STAR story matching a competency (case-insensitive).",
    )
    star_for.add_argument(
        "--competency",
        required=True,
        help="Competency to query for (matched ignoring case).",
    )

    star_sub.add_parser(
        "gaps",
        help=(
            "Show the expected competencies that have no STAR story "
            "(behavioral gaps)."
        ),
    )

    star_sub.add_parser("list", help="List every stored STAR story.")

    # --- company (company-specific view, optional Req 14) ----------------
    # A single read-only view selected by company name; no nested sub-actions
    # are needed. The required --name carries the target company, matched
    # case-insensitively by the service (Req 14.1).
    company_parser = subparsers.add_parser(
        "company",
        help=(
            "View problems and per-pattern counts for one company "
            "(optional, Req 14)."
        ),
    )
    company_parser.add_argument(
        "--name",
        required=True,
        help="Company to view (matched ignoring case).",
    )
    company_parser.set_defaults(func=cmd_company)

    # --- weakness (weakness report, optional Req 15) ---------------------
    # A single read-only, whole-report view; no arguments and no nested
    # sub-actions are needed. The report ranks every non-empty Pattern by
    # failure rate, so it takes no selector.
    weakness_parser = subparsers.add_parser(
        "weakness",
        help="Rank patterns by failure rate (optional, Req 15).",
    )
    weakness_parser.set_defaults(func=cmd_weakness)

    return parser


# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------


def _print_validation_errors(errors: list[ValidationError]) -> None:
    """Render a list of validation errors to stderr, one per offending field."""
    print("Validation failed:", file=sys.stderr)
    for error in errors:
        print(f"  {error.field}: {error.message}", file=sys.stderr)


def _format_optional(value: str) -> str:
    """Render an optional text field, showing a dash for the empty string."""
    return value if value else "-"


# ---------------------------------------------------------------------------
# Verb handlers
# ---------------------------------------------------------------------------


def cmd_log(app: Application, clock: Clock, args: argparse.Namespace) -> int:
    """Handle ``log``: create and schedule a new problem (Req 1.1)."""
    submission = Submission(
        title=args.title,
        rating=RecallRating[args.rating],
        difficulty=Difficulty[args.difficulty],
        url=args.url,
        pattern=args.pattern,
        company=args.company,
        notes=args.notes,
        time_taken_minutes=args.time,
    )

    result = app.logger.create(submission, clock.today)
    if result.is_err:
        # create only ever returns validation errors on its error channel.
        _print_validation_errors(result.error or [])
        return 1

    record = result.value
    assert record is not None  # noqa: S101 (an ok result always carries the record)
    print(f"Logged problem #{record.id}: {record.title}")
    print(f"  Difficulty: {record.difficulty.value}")
    print(f"  Status: {record.status.value}")
    print(f"  Next review: {record.next_review_date.isoformat()}")
    return 0


def cmd_edit(app: Application, clock: Clock, args: argparse.Namespace) -> int:
    """Handle ``edit``: change non-scheduling attributes of a record (Req 2.1)."""
    edit = EditFields(
        title=args.title,
        url=args.url,
        difficulty=(
            Difficulty[args.difficulty] if args.difficulty is not None else None
        ),
        pattern=args.pattern,
        company=args.company,
        notes=args.notes,
        time_taken_minutes=args.time,
    )

    result = app.logger.edit(args.id, edit)
    if result.is_err:
        error = result.error
        if isinstance(error, NotFoundError):
            print(
                error.message or f"Problem #{args.id} was not found.",
                file=sys.stderr,
            )
            return 1
        # Otherwise a list of validation errors (e.g. cleared title, bad difficulty).
        _print_validation_errors(error or [])
        return 1

    record = result.value
    assert record is not None  # noqa: S101 (an ok result always carries the record)
    print(f"Updated problem #{record.id}: {record.title}")
    print(f"  Difficulty: {record.difficulty.value}")
    print(f"  Pattern: {_format_optional(record.pattern)}")
    print(f"  Company: {_format_optional(record.company)}")
    return 0


def cmd_queue(app: Application, clock: Clock, args: argparse.Namespace) -> int:
    """Handle ``queue``: show the due-today review queue (Req 4.1)."""
    view: DueView = app.review_queue.due_today(clock.today)

    print(f"Problems due today: {view.count}")
    if view.is_empty:
        print("No problems due today.")  # empty-queue indication (Req 4.5)
    else:
        for record in view.due:
            print(
                f"  #{record.id}  {record.title}  "
                f"(due {record.next_review_date.isoformat()})"
            )

    # The weak-pattern suggestion is computed over all records, so it may appear
    # even when nothing is due today (Req 4.6); omit it entirely otherwise (4.7).
    if view.weak_pattern_suggestion is not None:
        print(
            "Suggested weak pattern to practice: "
            f"{view.weak_pattern_suggestion}"
        )
    return 0


def cmd_review(app: Application, clock: Clock, args: argparse.Namespace) -> int:
    """Handle ``review``: record a rating for a due problem (Req 5.1).

    Notes reveal (Req 16). By default the review summary is printed *without* the
    problem's notes, so opening a record for review keeps the stored notes hidden
    (Req 16.1) -- the summary below carries only the rescheduled status and next
    date. The optional ``--reveal-notes`` flag is the explicit reveal request:
    on a successful review it follows up with
    :meth:`ReviewQueue.reveal_notes`, printing the stored notes (Req 16.2) or an
    empty-notes indication when the record has none (Req 16.3). The review never
    modifies the notes, so revealing the same id immediately afterwards shows
    exactly what was stored.
    """
    result = app.review_queue.review(args.id, RecallRating[args.rating], clock.now)
    if result.is_err:
        error = result.error
        if isinstance(error, NotDueError):
            print(
                error.message
                or f"Problem #{args.id} is not due for review yet.",
                file=sys.stderr,
            )
            return 1
        if isinstance(error, NotFoundError):
            print(
                error.message or f"Problem #{args.id} was not found.",
                file=sys.stderr,
            )
            return 1
        # Otherwise a list of validation errors (invalid rating, Req 5.6).
        _print_validation_errors(error or [])
        return 1

    record = result.value
    assert record is not None  # noqa: S101 (an ok result always carries the record)
    print(f"Reviewed problem #{record.id}: {record.title}")
    print(f"  Status: {record.status.value}")
    print(f"  Next review: {record.next_review_date.isoformat()}")

    # Req 16.2 / 16.3 -- reveal the stored notes only on the explicit
    # ``--reveal-notes`` request; without the flag the notes stay hidden
    # (Req 16.1, the summary above prints none). review() does not touch the
    # notes, so revealing the same id now surfaces exactly what is stored. A
    # NotFoundError here is not expected (the record was just reviewed); handle
    # it defensively by leaving the notes unrendered.
    if args.reveal_notes:
        reveal = app.review_queue.reveal_notes(args.id)
        if reveal.is_ok:
            revealed = reveal.value
            assert revealed is not None  # noqa: S101 (an ok result carries the reveal)
            if revealed.is_empty:
                print("  Notes: (none)")  # Req 16.3 empty-notes indication
            else:
                print(f"  Notes: {revealed.text}")  # Req 16.2 revealed notes

    return 0


def cmd_list(app: Application, clock: Clock, args: argparse.Namespace) -> int:
    """Handle ``list``: list problems under the active filters (Req 6.1)."""
    filters = Filters(
        pattern=args.pattern,
        difficulty=(
            Difficulty[args.difficulty] if args.difficulty is not None else None
        ),
        company=args.company,
        status=Status[args.status] if args.status is not None else None,
    )

    records = app.tracker.list(filters)
    if not records:
        print("No matching problems.")  # empty-result indication (Req 6.7)
        return 0

    for record in records:
        print(
            f"  #{record.id}  {record.title}  "
            f"[{record.difficulty.value}]  "
            f"pattern={_format_optional(record.pattern)}  "
            f"status={record.status.value}  "
            f"next={record.next_review_date.isoformat()}"
        )
    return 0


def cmd_dashboard(app: Application, clock: Clock, args: argparse.Namespace) -> int:
    """Handle ``dashboard``: render the readiness dashboard (Req 8-11)."""
    view = app.dashboard.assemble(clock.today, clock.tz)

    # --- Pattern coverage (Req 8.1, 8.7) ---------------------------------
    print("Pattern coverage:")
    coverage = view.coverage
    if not coverage.counts:
        print("  (no patterns recorded yet)")  # Req 8.7 empty state
    else:
        for pattern, count in coverage.counts.items():
            confidence = coverage.confidences[pattern]
            print(f"  {pattern}: {count} problem(s), confidence {confidence}/100")
        if coverage.weak_pattern is not None:
            print(f"  Weakest pattern: {coverage.weak_pattern}")

    # --- Difficulty mix (Req 9.1, 9.4) -----------------------------------
    print("Difficulty mix:")
    difficulty = view.difficulty
    for level in (Difficulty.Easy, Difficulty.Medium, Difficulty.Hard):
        count = difficulty.counts[level]
        if difficulty.percentages is None:
            # No records: counts only, no percentages displayed (Req 9.4).
            print(f"  {level.value}: {count}")
        else:
            print(f"  {level.value}: {count} ({difficulty.percentages[level]}%)")

    # --- Weekly volume (Req 10.1) ----------------------------------------
    print("Weekly volume (trailing 8 weeks):")
    for bucket in view.weekly_volume:
        print(f"  week of {bucket.week_start.isoformat()}: {bucket.count}")

    # --- Study streak (Req 10.3) -----------------------------------------
    print(f"Study streak: {view.study_streak} day(s)")

    # --- Readiness and focus-here-next (Req 11.1, 11.9) ------------------
    readiness: Readiness = view.readiness
    print(f"Readiness score: {readiness.score}/100")
    if readiness.focus_kind == "none":
        print("  Focus here next: log a problem to get started")  # Req 11.9
    elif readiness.focus_pattern is not None:
        print(f"  Focus here next: practice {readiness.focus_pattern}")
    else:
        print(f"  Focus here next: {readiness.focus_kind}")
    return 0


def cmd_sd(app: Application, clock: Clock, args: argparse.Namespace) -> int:
    """Handle ``sd``: the optional system-design topic checklist (Req 12).

    Builds the optional :class:`SystemDesignTopicService` from the shared store
    (so the application graph stays unchanged) and dispatches on
    ``args.sd_action``:

    * ``add`` -- add a topic by name (Req 12.1); a missing/duplicate name is
      rejected to stderr with a non-zero exit (Req 12.5, 12.6).
    * ``set`` -- set a topic's confidence (Req 12.2); an unknown id or an
      out-of-range confidence is rejected to stderr with a non-zero exit
      (Req 12.7).
    * ``list`` -- show every topic with its confidence (Req 12.4). This is also
      the default when ``sd`` is invoked with no sub-action.

    Successful results go to stdout and rejections to stderr, returning ``0`` on
    success and ``1`` on any rejection, matching the other verbs.
    """
    service = SystemDesignTopicService(app.store)
    action = args.sd_action

    if action == "add":
        result = service.add(args.name)
        if result.is_err:
            # add only ever returns name validation errors on its error channel.
            _print_validation_errors(result.error or [])
            return 1
        topic = result.value
        assert topic is not None  # noqa: S101 (an ok result always carries the topic)
        print(
            f"Added topic #{topic.id}: {topic.name} "
            f"(confidence {topic.confidence}/5)"
        )
        return 0

    if action == "set":
        result = service.set_confidence(args.id, args.confidence)
        if result.is_err:
            error = result.error
            if isinstance(error, NotFoundError):
                print(
                    error.message
                    or f"System-design topic #{args.id} was not found.",
                    file=sys.stderr,
                )
                return 1
            # Otherwise a list of validation errors (invalid confidence, Req 12.7).
            _print_validation_errors(error or [])
            return 1
        topic = result.value
        assert topic is not None  # noqa: S101 (an ok result always carries the topic)
        print(
            f"Updated topic #{topic.id}: {topic.name} "
            f"(confidence {topic.confidence}/5)"
        )
        return 0

    # action == "list" or None -> show the checklist (Req 12.4). Treating a bare
    # ``sd`` as "list" gives the verb a useful no-argument default.
    topics = service.list()
    if not topics:
        print("No system-design topics yet.")  # empty-checklist indication
        return 0
    for topic in topics:
        print(f"  #{topic.id}  {topic.name}  confidence {topic.confidence}/5")
    return 0


def cmd_star(app: Application, clock: Clock, args: argparse.Namespace) -> int:
    """Handle ``star``: the optional STAR story bank (Req 13).

    Builds the optional :class:`StarStoryService` from the shared store (so the
    application graph stays unchanged) and dispatches on ``args.star_action``:

    * ``add`` -- add a story with a title and a competency tag (Req 13.1); a
      missing/whitespace title or competency tag is rejected to stderr with a
      non-zero exit (Req 13.4, 13.5).
    * ``for`` -- show every story whose competency tag matches the requested
      competency, case-insensitively (Req 13.2); an empty match prints an
      empty-result indication.
    * ``gaps`` -- show the Expected_Competencies with no matching story as
      behavioral gaps (Req 13.3); none left prints a fully-covered indication.
    * ``list`` -- show every stored story. This is also the default when
      ``star`` is invoked with no sub-action.

    Successful results go to stdout and rejections to stderr, returning ``0`` on
    success and ``1`` on any rejection, matching the other verbs.
    """
    service = StarStoryService(app.store)
    action = args.star_action

    if action == "add":
        result = service.add(args.title, args.competency)
        if result.is_err:
            # add only ever returns title/competency validation errors here.
            _print_validation_errors(result.error or [])
            return 1
        story = result.value
        assert story is not None  # noqa: S101 (an ok result always carries the story)
        print(f"Added STAR story #{story.id}: {story.title} [{story.competency}]")
        return 0

    if action == "for":
        stories = service.stories_for(args.competency)
        if not stories:
            # empty-result indication for a competency with no stored stories.
            print(f"No STAR stories for {args.competency}.")
            return 0
        for story in stories:
            print(f"  #{story.id}  {story.title}  [{story.competency}]")
        return 0

    if action == "gaps":
        gaps = service.behavioral_gaps()
        if not gaps:
            print(
                "No behavioral gaps \u2014 every expected competency is covered."
            )
            return 0
        print(f"Behavioral gaps: {', '.join(gaps)}")
        return 0

    # action == "list" or None -> show every stored story (Req 13.1). Treating a
    # bare ``star`` as "list" gives the verb a useful no-argument default.
    stories = service.list()
    if not stories:
        print("No STAR stories yet.")  # empty-bank indication
        return 0
    for story in stories:
        print(f"  #{story.id}  {story.title}  [{story.competency}]")
    return 0


def cmd_company(app: Application, clock: Clock, args: argparse.Namespace) -> int:
    """Handle ``company``: the optional company-specific view (Req 14).

    Builds the optional :class:`CompanyViewService` from the shared store (so the
    application graph stays unchanged), looks up the company named by
    ``--name`` (matched case-insensitively by the service, Req 14.1) and renders:

    * **Empty result** (Req 14.3): when no record's company tag matches, prints an
      empty-result indication and returns ``0`` -- the read succeeded, there was
      simply nothing to show.
    * **Matching records** (Req 14.1): otherwise prints each matching
      Problem_Record (id, title, difficulty, pattern, status) under a header.
    * **Per-pattern counts** (Req 14.2): then prints the count of matching records
      grouped by Pattern, rendering the empty-string Pattern as ``(none)``.

    This is a read-only view, so it always returns ``0``; there is no rejection
    path. Output goes to stdout, matching the other read verbs (``queue``,
    ``list``).
    """
    service = CompanyViewService(app.store)
    view = service.view(args.name)

    if view.is_empty:
        # empty-result indication; the read succeeded, so exit 0 (Req 14.3).
        print(f"No problems found for company {args.name}.")
        return 0

    # Matching records (Req 14.1).
    print(f"Problems for {args.name}:")
    for record in view.records:
        print(
            f"  #{record.id}  {record.title}  "
            f"[{record.difficulty.value}]  "
            f"pattern={_format_optional(record.pattern)}  "
            f"status={record.status.value}"
        )

    # Per-Pattern counts of the matching records (Req 14.2). The empty-string
    # Pattern key, if present, renders as "(none)" so it reads clearly as a label.
    print("Pattern counts:")
    for pattern, count in view.pattern_counts.items():
        label = pattern if pattern else "(none)"
        print(f"  {label}: {count}")
    return 0


def cmd_weakness(app: Application, clock: Clock, args: argparse.Namespace) -> int:
    """Handle ``weakness``: the optional weakness report (Req 15).

    Builds the optional :class:`WeaknessReportService` from the shared store (so
    the application graph stays unchanged), asks for the ranked report and
    renders:

    * **Empty report** (Req 15.3): when no record has a non-empty Pattern (the
      service returns the empty list -- covering both "no records at all" and
      "every record's Pattern is empty"), prints an empty indication and returns
      ``0`` -- the read succeeded, there was simply nothing to rank.
    * **Ranked rows** (Req 15.2): otherwise prints a header followed by one line
      per Pattern in the order the service already produced (failure rate
      descending, then total count descending, then Pattern name ascending), so
      the CLI does no sorting of its own.

    This is a read-only view, so it always returns ``0``; there is no rejection
    path. Output goes to stdout, matching the other read verbs (``queue``,
    ``list``, ``company``).
    """
    service = WeaknessReportService(app.store)
    rows = service.report()

    if not rows:
        # empty weakness-report indication; the read succeeded, so exit 0 (Req 15.3).
        print("No weakness data yet.")
        return 0

    # Rows arrive already ordered per Req 15.2; render them in that order.
    print("Weakness report (highest failure rate first):")
    for row in rows:
        print(
            f"  {row.pattern}: {row.failure_rate}% failed "
            f"({row.total} problem(s))"
        )
    return 0


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------


def run(
    argv: list[str] | None = None,
    *,
    app: Application | None = None,
    clock: Clock | None = None,
) -> int:
    """Parse ``argv``, build/inject the app and clock, and dispatch a verb.

    ``app`` and ``clock`` may be injected (primarily by tests) to drive the
    dispatch against a temporary database and a fixed clock; when omitted they
    are built from the system clock and the resolved database path. ``--db``
    (when given and ``app`` is not injected) points the
    :class:`~prep_tracker.app.Application` at a specific database file.

    Returns ``0`` on success, the handler's non-zero code on a rejection, or
    ``2`` when no verb was supplied (after printing usage).
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help(sys.stderr)
        return 2

    if clock is None:
        clock = resolve_clock()
    if app is None:
        db_path = Path(args.db) if args.db else None
        app = build_application(db_path=db_path)

    handler = args.func
    return handler(app, clock, args)


def main(argv: list[str] | None = None) -> int:
    """Console-script entry point: dispatch ``sys.argv`` through :func:`run`."""
    return run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
