"""Review_Queue service.

Builds the due-today queue (records due on or before today, ordered, counted,
with the weak-pattern hint) and performs the review action (reschedule via the
SRS_Engine, derive status, record the timestamp, persist) per Requirements 4
and 5.

The service is a thin shell over the Data_Store and the pure dashboard core:
``due_today`` reads every record via ``DataStore.load_all()`` and reuses
``domain.dashboard.weak_pattern`` so the queue's "practice this pattern" hint can
never diverge from the Dashboard's own weak-pattern definition (Req 4.6, 4.7).

Empty-queue indication
----------------------
``DueView`` carries an explicit ``is_empty`` flag alongside ``count`` so the
caller does not have to re-derive "is the queue empty?" from the list. The flag
is exactly ``count == 0``; when it is ``True`` the CLI renders the empty-queue
message (Req 4.5) and there is nothing to review.

Weak-pattern suggestion scope
-----------------------------
The weak pattern is computed over *all* loaded records, not just the due subset:
Req 4.6 ties the suggestion to the Dashboard's weak Pattern, and the Dashboard
computes that over the whole record set (Req 8.4-8.6). ``weak_pattern_suggestion``
is the pattern name to practice when one exists, or ``None`` when no record has a
non-empty Pattern, in which case the suggestion is omitted entirely (Req 4.7).

Review action and error channel
-------------------------------
``review`` records a Recall_Rating against a Due_Problem: it validates the rating
(Req 5.6), rejects a record that is not currently due (Req 5.7) or that does not
exist, and otherwise reschedules via :func:`~prep_tracker.domain.srs.schedule`
(Req 5.1), derives the Status (Req 5.2), records the review timestamp (Req 5.3),
persists the updated record and appends a review event (Req 5.4). Because the new
``next_review_date`` is always strictly after today, the reviewed record leaves
today's due set on the next :meth:`ReviewQueue.due_today` (Req 5.5).

Expected, business-rule rejections are returned as values on the
:class:`~prep_tracker.services.result.Result` error channel, never raised, so the
caller must handle them (see design.md, "Error Handling"):

* an invalid rating returns ``list[ValidationError]`` -- the same
  ``ValidationError("rating", "invalid_enum", ...)`` shape ``ProblemLogger.create``
  produces for Req 1.5, so the rating error reads identically wherever it is
  reported (the design's Error Handling table specifies exactly this for Req 5.6);
* a not-currently-due record returns :class:`NotDueError` (Req 5.7);
* a missing id returns :class:`~prep_tracker.services.problem_logger.NotFoundError`
  -- reused from the logger (rather than redefined) so a "not found" outcome has a
  single shape across services. The review error channel is therefore
  ``ReviewError = list[ValidationError] | NotDueError | NotFoundError``.

On every rejection the stored record is left exactly as it was (no write). A
persistence failure is *exceptional*, not a business rule: the Data_Store raises
:class:`~prep_tracker.persistence.store.StoreWriteError`, which propagates out of
``review`` rather than being folded into the ``Result`` (matching create/edit).

Notes reveal during review (Requirement 16, optional)
-----------------------------------------------------
Past notes are a *presentation* concern over data already stored on
``ProblemRecord.notes`` (design.md, "Optionality and extension points"): the
queue never copies the notes into the due-today view, so opening a record for
review leaves the stored notes hidden (Req 16.1). ``open_for_review`` returns a
:class:`ReviewCardView` that carries the visible review fields but *structurally
omits* the notes text -- "hidden" is a property of the value's shape, not a
convention the caller has to remember to honour. ``reveal_notes`` is the
explicit, separate request that surfaces the stored notes (Req 16.2); when those
notes are the empty string it returns an empty-notes *indication*
(``RevealedNotes(text=None, is_empty=True)``) rather than an empty string
(Req 16.3), so the caller never has to distinguish "no notes" from a blank
reveal itself. Both methods load via ``DataStore.get`` and, like ``review``,
return a :class:`~prep_tracker.services.problem_logger.NotFoundError` on the
:class:`~prep_tracker.services.result.Result` error channel for an unknown id
(never raised) -- a missing record is a handled, business-rule outcome.

``due_today`` is implemented in Task 9.1; ``review`` in Task 9.5; the
notes-reveal methods (``open_for_review`` / ``reveal_notes``) in Task 19.1.
_Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 16.1, 16.2, 16.3_
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime

from prep_tracker.domain.dashboard import weak_pattern
from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    ScheduleState,
    Status,
)
from prep_tracker.domain.srs import schedule
from prep_tracker.domain.status import derive_status
from prep_tracker.domain.validation import CODE_INVALID_ENUM, ValidationError
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.problem_logger import NotFoundError
from prep_tracker.services.result import Result

__all__ = [
    "DueView",
    "NotDueError",
    "ReviewCardView",
    "ReviewError",
    "ReviewQueue",
    "RevealedNotes",
]


@dataclass
class DueView:
    """The due-today queue presented to the user (Requirement 4).

    This is the value returned by :meth:`ReviewQueue.due_today`; the CLI renders
    it (the ordered list, the count, the empty-queue message and the optional
    practice suggestion) without performing any further computation.

    Attributes:
        due: The Due_Problems -- every Problem_Record whose ``next_review_date``
            is on or before ``today`` (Req 4.1) and none whose date is later
            (Req 4.2) -- ordered primarily by ``next_review_date`` ascending and,
            within an equal date, by ``title`` ascending (Req 4.3). Empty when
            nothing is due.
        count: The number of Due_Problems, equal to ``len(due)`` (Req 4.4).
        is_empty: ``True`` when no record is due (``count == 0``); the
            empty-queue indication the CLI renders (Req 4.5).
        weak_pattern_suggestion: The weak Pattern to practice when the Dashboard
            identifies one (Req 4.6), computed over all records via
            :func:`~prep_tracker.domain.dashboard.weak_pattern`; ``None`` when no
            non-empty Pattern exists, in which case the suggestion is omitted
            (Req 4.7).
    """

    due: list[ProblemRecord]
    count: int
    is_empty: bool
    weak_pattern_suggestion: str | None


@dataclass(frozen=True)
class NotDueError:
    """A review was attempted on a Problem_Record that is not currently due (Req 5.7).

    Returned (never raised) on the :class:`~prep_tracker.services.result.Result`
    error channel so a not-due review is an explicit, handled outcome that writes
    nothing and leaves the record unchanged -- it is a business-rule rejection,
    not an I/O failure (see design.md, "Error Handling"). Frozen so it is an
    immutable value object that compares and hashes by its contents.

    Attributes:
        problem_id: The id of the record whose review was rejected because its
            ``next_review_date`` is after today.
        message: A human-readable description of the failure; defaults to the
            empty string so the design's ``NotDueError(id)`` shorthand also
            constructs cleanly.
    """

    problem_id: int
    message: str = ""


# The error channel of ``ReviewQueue.review``: a review is rejected by an invalid
# rating (a list of field-level errors, Req 5.6 -- the same ``ValidationError``
# shape ``ProblemLogger.create`` uses for Req 1.5, per the design's Error Handling
# table), because the record is not currently due (:class:`NotDueError`, Req 5.7),
# or because no record carries the id (:class:`NotFoundError`, reused from the
# logger). The design sketches this method's error type as a generic ``Error``;
# this union names the three concrete shapes that actually flow through it so each
# ``review`` call site can discriminate them explicitly.
ReviewError = list[ValidationError] | NotDueError | NotFoundError


@dataclass(frozen=True)
class ReviewCardView:
    """The review view of a Problem_Record with its notes kept hidden (Req 16.1).

    Returned (wrapped in a :class:`~prep_tracker.services.result.Result`) by
    :meth:`ReviewQueue.open_for_review`. It carries the fields the CLI renders on
    a review card -- the metadata and current Status -- but **deliberately omits
    the notes text**: opening a record for review must keep the stored notes
    hidden (Req 16.1), and modelling that as the *absence* of a notes field makes
    "hidden" structural rather than a rule the caller must remember to honour. To
    actually see the notes the caller makes the separate, explicit
    :meth:`ReviewQueue.reveal_notes` request (Req 16.2). Frozen so the view is an
    immutable value object.

    Attributes:
        problem_id: The id of the record opened for review.
        title: The record's title.
        url: The record's URL (``""`` when none was stored).
        difficulty: The record's Problem_Difficulty.
        pattern: The record's Pattern (``""`` when none was stored).
        company: The record's company tag (``""`` when none was stored).
        status: The record's current Status.
        time_taken_minutes: The recorded time taken, or ``None`` when unset.
        notes_available: ``True`` when the stored notes are non-empty -- a hint
            the CLI can use to offer the reveal action. This exposes only
            *whether* notes exist, never their content; the notes text itself is
            surfaced solely by :meth:`ReviewQueue.reveal_notes` (Req 16.2).
        notes_hidden: Always ``True`` -- a self-documenting flag making explicit
            that this view does not carry the notes text (Req 16.1).
    """

    problem_id: int
    title: str
    url: str
    difficulty: Difficulty
    pattern: str
    company: str
    status: Status
    time_taken_minutes: int | None
    notes_available: bool
    notes_hidden: bool = True


@dataclass(frozen=True)
class RevealedNotes:
    """The outcome of revealing a record's notes during a review (Req 16.2, 16.3).

    Returned (wrapped in a :class:`~prep_tracker.services.result.Result`) by
    :meth:`ReviewQueue.reveal_notes`. The two acceptance criteria are encoded as
    two distinct shapes so the caller never has to inspect the text to tell them
    apart:

    * **non-empty notes (Req 16.2)** -> ``RevealedNotes(text=<the notes>,
      is_empty=False)``: the stored notes are surfaced for display;
    * **empty notes (Req 16.3)** -> ``RevealedNotes(text=None, is_empty=True)``:
      an empty-notes *indication*, not an empty string, so the CLI renders a
      "no notes" message rather than blank output.

    Frozen so the result is an immutable value object that compares by contents.

    Attributes:
        text: The stored notes to display when they are non-empty (Req 16.2);
            ``None`` when the record's notes attribute is the empty string, in
            which case ``is_empty`` flags the empty-notes indication (Req 16.3).
        is_empty: ``True`` exactly when the record's stored notes are the empty
            string -- the empty-notes indication (Req 16.3); ``False`` when
            ``text`` carries notes to display (Req 16.2).
    """

    text: str | None
    is_empty: bool


class ReviewQueue:
    """Builds the due-today queue and performs the review action (Req 4, 5).

    Like the other services, this is pure orchestration over the Data_Store and
    the pure domain core: it loads records, filters/orders/counts them, and
    borrows the weak-pattern definition from ``domain.dashboard`` rather than
    re-implementing it.
    """

    def __init__(self, store: DataStore) -> None:
        """Construct the queue over a Data_Store.

        Args:
            store: The persistence adapter; ``due_today`` reads it via
                ``load_all()`` and ``review`` (Task 9.5) will write through it.
        """
        self._store = store

    def due_today(self, today: date) -> DueView:
        """Build the due-today queue for ``today`` (Requirement 4).

        Loads every Problem_Record and keeps those whose ``next_review_date`` is
        on or before ``today`` (Req 4.1), which by construction excludes any
        record dated after ``today`` (Req 4.2). The kept records are ordered by
        ``(next_review_date, title)`` ascending -- primarily by date, then by
        title within a shared date (Req 4.3). The resulting :class:`DueView`
        carries the count (Req 4.4), the empty-queue flag (Req 4.5) and the
        weak-Pattern practice suggestion.

        The suggestion is the Dashboard's weak Pattern computed over *all*
        loaded records (not just the due subset), so it matches the Dashboard's
        own callout: a pattern name when one exists (Req 4.6) or ``None`` when no
        record has a non-empty Pattern, omitting the suggestion (Req 4.7).

        Args:
            today: The current local date used as the due cutoff.

        Returns:
            A :class:`DueView` with the ordered due list, its count, the
            empty-queue flag and the optional weak-Pattern suggestion.
        """
        records = self._store.load_all()

        # Req 4.1/4.2 -- keep records due on or before today, drop later ones;
        # Req 4.3 -- order by next_review_date, then title, both ascending.
        due = sorted(
            (record for record in records if record.next_review_date <= today),
            key=lambda record: (record.next_review_date, record.title),
        )
        count = len(due)  # Req 4.4

        return DueView(
            due=due,
            count=count,
            is_empty=count == 0,  # Req 4.5 empty-queue indication
            # Req 4.6/4.7 -- weak pattern over ALL records (the Dashboard's
            # definition); None when no non-empty Pattern exists -> omitted.
            weak_pattern_suggestion=weak_pattern(records),
        )

    def review(
        self, problem_id: int, rating: RecallRating, now: datetime
    ) -> Result[ProblemRecord, ReviewError]:
        """Complete a review of a Due_Problem by recording a Recall_Rating (Req 5).

        Validates the rating, rejects a missing or not-currently-due record, and
        otherwise reschedules the record, derives its Status, records the review
        timestamp, persists it and appends a review event. On any rejection the
        stored record is left exactly as it was (no write).

        Flow:

        1. **Invalid rating (Req 5.6).** ``rating`` is typed as a
           :class:`~prep_tracker.domain.models.RecallRating`, but the CLI may pass
           arbitrary input, so it is checked defensively at the boundary before
           any I/O. A non-member is rejected with a ``list[ValidationError]``
           identifying the offending rating -- the same shape ``create`` produces
           for Req 1.5 -- and **nothing is written**.
        2. **Not found.** If no record carries ``problem_id`` the review is
           rejected with :class:`~prep_tracker.services.problem_logger.NotFoundError`
           and nothing is written (there is no record to review).
        3. **Not due (Req 5.7).** The record must be currently due -- its
           ``next_review_date`` on or before today (``today = now.date()``). A
           record dated after today is rejected with :class:`NotDueError` and left
           **unchanged**.
        4. **Reschedule and persist (Req 5.1-5.5).** Otherwise the prior scheduling
           state is run through :func:`~prep_tracker.domain.srs.schedule` recorded
           on today's date (Req 5.1), the Status is derived from the rating
           (Req 5.2), the review timestamp is recorded (Req 5.3), the updated
           record is persisted and a review event appended (Req 5.4), and the
           updated record is returned. The new ``next_review_date`` is strictly
           after today (the interval is at least 1 day), so the record leaves
           today's due set the next time :meth:`due_today` is computed (Req 5.5).

        Args:
            problem_id: The id of the record to review.
            rating: The recorded :class:`~prep_tracker.domain.models.RecallRating`;
                validated defensively (Req 5.6).
            now: The moment the review is recorded. ``now.date()`` is both the due
                cutoff and the date the rating is recorded; ``now`` (to 1-second
                precision) becomes the record's ``last_reviewed_at`` and the review
                event's timestamp.

        Returns:
            ``Result.ok(record)`` with the rescheduled, persisted record on
            success; or ``Result.err(...)`` carrying a ``list[ValidationError]``
            for an invalid rating (Req 5.6), a :class:`NotDueError` for a record
            that is not currently due (Req 5.7), or a
            :class:`~prep_tracker.services.problem_logger.NotFoundError` for an
            unknown id.

        Raises:
            prep_tracker.persistence.store.StoreWriteError: If the underlying
                write fails. This infrastructure error is propagated rather than
                returned on the error channel; the last committed store state is
                left intact (Req 7.5).
        """
        # Req 5.6 -- validate the rating at the boundary, before any I/O or
        # mutation. Use the same ValidationError("rating", "invalid_enum", ...)
        # shape create uses (design "Error Handling" table), naming the offending
        # value so the error identifies the invalid Recall_Rating.
        if not isinstance(rating, RecallRating):
            return Result.err(
                [
                    ValidationError(
                        "rating",
                        CODE_INVALID_ENUM,
                        "Recall rating must be one of Again, Hard, Good, or "
                        f"Easy; got {rating!r}.",
                    )
                ]
            )

        # A missing record is rejected with a not-found error; nothing is written.
        existing = self._store.get(problem_id)
        if existing is None:
            return Result.err(
                NotFoundError(
                    problem_id,
                    f"No Problem_Record with id {problem_id} was found; "
                    "the review was not applied.",
                )
            )

        # Req 5.7 -- the record must be currently due (next_review_date <= today);
        # a record dated after today is rejected and left UNCHANGED (no write).
        today = now.date()
        if existing.next_review_date > today:
            return Result.err(
                NotDueError(
                    problem_id,
                    f"Problem_Record {problem_id} is not due until "
                    f"{existing.next_review_date.isoformat()} (today is "
                    f"{today.isoformat()}); the review was not applied.",
                )
            )

        # Req 5.1 -- reschedule from the record's prior scheduling state, recording
        # the rating on today's date. schedule() is the same engine used at
        # creation, so review stays on one code path.
        prior_state = ScheduleState(
            ease_factor=existing.ease_factor,
            interval_days=existing.interval_days,
            repetition_count=existing.repetition_count,
            next_review_date=existing.next_review_date,
        )
        new_state = schedule(prior_state, rating, today)

        # Req 5.2 -- Status is always derived from the most recent rating.
        status = derive_status(rating)

        # Req 5.3 -- record the review timestamp at 1-second precision (the store's
        # persisted precision, Req 7.8), so the returned record equals a reload and
        # the record and its review event carry the same instant.
        reviewed_at = now.replace(microsecond=0)

        updated = replace(
            existing,
            ease_factor=new_state.ease_factor,
            interval_days=new_state.interval_days,
            repetition_count=new_state.repetition_count,
            next_review_date=new_state.next_review_date,
            status=status,
            most_recent_rating=rating,
            last_reviewed_at=reviewed_at,
        )

        # Req 5.4 -- persist the rescheduled record, then append the review event
        # to the timeline. update commits first; a StoreWriteError from either
        # write is an infrastructure failure and propagates (it is not folded into
        # the Result error channel, matching create/edit).
        self._store.update(updated)
        self._store.append_review_event(problem_id, reviewed_at, rating)

        # Req 5.5 -- new next_review_date is strictly after today (interval >= 1),
        # so the record leaves today's due set when due_today is recomputed.
        return Result.ok(updated)

    def open_for_review(
        self, problem_id: int
    ) -> Result[ReviewCardView, NotFoundError]:
        """Open a Problem_Record for review with its notes hidden (Req 16.1).

        Loads the record and returns a :class:`ReviewCardView` of its visible
        review fields. The view **does not carry the notes text**: opening a
        record for review keeps the stored notes hidden (Req 16.1), and that is
        enforced structurally by the view's shape rather than left to the
        caller. The notes are surfaced only by the separate, explicit
        :meth:`reveal_notes` request (Req 16.2).

        The view's ``notes_available`` flag reports *whether* the stored notes
        are non-empty -- a hint the CLI can use to offer the reveal action --
        without exposing their content.

        Args:
            problem_id: The id of the record to open for review.

        Returns:
            ``Result.ok(view)`` with the notes-hidden :class:`ReviewCardView` on
            success; or ``Result.err(NotFoundError(...))`` when no record carries
            ``problem_id``.
        """
        existing = self._store.get(problem_id)
        if existing is None:
            return Result.err(
                NotFoundError(
                    problem_id,
                    f"No Problem_Record with id {problem_id} was found; "
                    "it could not be opened for review.",
                )
            )

        # Req 16.1 -- build the view from the visible fields only; the notes text
        # is intentionally NOT copied across, so it stays hidden until the caller
        # explicitly requests it via reveal_notes (Req 16.2). notes_available
        # reports only whether notes exist, never their content.
        return Result.ok(
            ReviewCardView(
                problem_id=problem_id,
                title=existing.title,
                url=existing.url,
                difficulty=existing.difficulty,
                pattern=existing.pattern,
                company=existing.company,
                status=existing.status,
                time_taken_minutes=existing.time_taken_minutes,
                notes_available=existing.notes != "",
                notes_hidden=True,
            )
        )

    def reveal_notes(
        self, problem_id: int
    ) -> Result[RevealedNotes, NotFoundError]:
        """Reveal the stored notes of a Problem_Record during review (Req 16.2, 16.3).

        This is the explicit request that surfaces the notes kept hidden by
        :meth:`open_for_review` (Req 16.1). It loads the record and returns a
        :class:`RevealedNotes`:

        * when the stored notes are non-empty, ``RevealedNotes(text=<notes>,
          is_empty=False)`` carries the notes to display (Req 16.2);
        * when the stored notes are the empty string, ``RevealedNotes(text=None,
          is_empty=True)`` is the empty-notes *indication* -- distinct from a
          string of notes so the caller shows a "no notes" message rather than
          blank output (Req 16.3).

        Args:
            problem_id: The id of the record whose notes to reveal.

        Returns:
            ``Result.ok(revealed)`` with the :class:`RevealedNotes` on success;
            or ``Result.err(NotFoundError(...))`` when no record carries
            ``problem_id``.
        """
        existing = self._store.get(problem_id)
        if existing is None:
            return Result.err(
                NotFoundError(
                    problem_id,
                    f"No Problem_Record with id {problem_id} was found; "
                    "its notes could not be revealed.",
                )
            )

        # Req 16.3 -- empty stored notes reveal as an empty-notes indication
        # (text=None, is_empty=True), NOT as the empty string, so the caller can
        # render a distinct "no notes" message.
        if existing.notes == "":
            return Result.ok(RevealedNotes(text=None, is_empty=True))

        # Req 16.2 -- non-empty notes are surfaced verbatim for display.
        return Result.ok(RevealedNotes(text=existing.notes, is_empty=False))
