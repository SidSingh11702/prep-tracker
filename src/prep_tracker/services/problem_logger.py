"""Problem_Logger service.

Creates new Problem_Records (validate -> initialize SRS -> schedule the first
rating -> derive status -> persist) and edits existing ones while preserving
all scheduling state (Requirements 1 and 2).

``create`` (Task 8.1) is the only writer for *new* records: it validates the
submission, and only on success initializes the SRS state, schedules the first
recorded rating, derives the status, fills omitted optional fields with their
defaults, persists via the Data_Store, and returns the created record wrapped in
a :class:`~prep_tracker.services.result.Result`. ``edit`` (Task 8.3) mutates
non-scheduling attributes only.

Error channels (see design.md, "Error Handling"):

* A validation failure is an *expected* outcome returned as a value:
  ``create`` returns ``Result.err(list[ValidationError])`` and persists nothing
  (Req 1.10); ``edit`` likewise returns its validation errors and writes nothing
  (Req 2.2, 2.4). ``edit`` additionally returns ``Result.err(NotFoundError)``
  when the target record does not exist (Req 2.5). Its error channel is therefore
  ``EditError = list[ValidationError] | NotFoundError`` -- the two business-rule
  rejections the design's generic ``Error`` placeholder stands for here.
* A persistence failure is *exceptional*: the Data_Store raises
  :class:`~prep_tracker.persistence.store.StoreWriteError`, which is allowed to
  propagate out of ``create`` and ``edit``. The ``Result`` error channel is
  reserved for expected, business-rule outcomes; an infrastructure write failure
  is not folded into it.

Implemented in Task 8.1 of the implementation plan (``create``) and Task 8.3
(``edit``).
_Requirements: 1.1, 1.6, 1.7, 1.8, 1.9, 1.10, 2.1, 2.3, 2.5_
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

from prep_tracker.domain.models import (
    EditFields,
    ProblemRecord,
    Submission,
)
from prep_tracker.domain.srs import initial_state, schedule
from prep_tracker.domain.status import derive_status
from prep_tracker.domain.validation import (
    ValidationError,
    validate_edit,
    validate_submission,
)
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.result import Result

__all__ = ["ProblemLogger", "NotFoundError", "EditError"]


@dataclass(frozen=True)
class NotFoundError:
    """The edited Problem_Record does not exist in the Data_Store (Req 2.5).

    Returned (never raised) on the :class:`~prep_tracker.services.result.Result`
    error channel so a missing-record edit is an explicit, handled outcome that
    writes nothing -- it is a business-rule rejection, not an I/O failure (see
    design.md, "Error Handling"). Frozen so it is an immutable value object that
    compares and hashes by its contents.

    Attributes:
        problem_id: The id the caller asked to edit but that no stored record
            carries.
        message: A human-readable description of the failure; defaults to the
            empty string so the design's ``NotFoundError(id)`` shorthand also
            constructs cleanly.
    """

    problem_id: int
    message: str = ""


# The error channel of ``ProblemLogger.edit``: an edit is rejected either by
# validation (a list of field-level errors, Req 2.2/2.4) or because the target
# record does not exist (Req 2.5). The design sketches this method's error type
# as a generic ``Error``; this union names the two concrete shapes that actually
# flow through it so each ``edit`` call site can discriminate them explicitly.
EditError = list[ValidationError] | NotFoundError


class ProblemLogger:
    """Creates and edits Problem_Records, orchestrating the pure domain core.

    The logger owns no business logic of its own beyond sequencing: validation,
    scheduling and status derivation all live in the pure ``domain`` modules,
    and persistence lives in the :class:`~prep_tracker.persistence.store.DataStore`.
    This class wires them together for the create/edit use cases (Req 1, 2).
    """

    def __init__(self, store: DataStore) -> None:
        """Construct the logger over a Data_Store.

        Args:
            store: The persistence adapter used to insert and update records.
        """
        self._store = store

    def create(
        self, submission: Submission, today: date
    ) -> Result[ProblemRecord, list[ValidationError]]:
        """Validate, schedule, and persist a new Problem_Record (Req 1).

        On a valid submission this initializes the SRS state (Ease_Factor 2.5,
        Repetition_Count 0 -- Req 1.7), treats the submitted rating as the first
        *recorded* rating by running it through :func:`schedule` (Req 1.8),
        derives the Status from that rating (Req 1.9), fills omitted optional
        text fields with the empty string and leaves the time taken unset
        (Req 1.6 -- the :class:`~prep_tracker.domain.models.Submission` defaults
        already provide these), persists via the store (Req 1.1) and returns the
        stored record (now carrying its assigned ``id``).

        Validation runs first and is the gate: an invalid submission returns its
        errors and **nothing is written** (Req 1.10).

        Args:
            submission: The new-problem submission to log.
            today: The creation date; used as the date the first rating is
                recorded and stored as the record's ``created_date``.

        Returns:
            ``Result.ok(record)`` with the persisted record on success, or
            ``Result.err(errors)`` carrying every
            :class:`~prep_tracker.domain.validation.ValidationError` found when
            the submission is invalid (Req 1.3-1.5, 1.10).

        Raises:
            prep_tracker.persistence.store.StoreWriteError: If the underlying
                write fails. This infrastructure error is propagated rather than
                returned on the validation-error channel; the last committed
                store state is left intact (Req 7.5).
        """
        # Req 1.10 -- validate before creating anything; create only on success.
        errors = validate_submission(submission)
        if errors:
            return Result.err(errors)

        # Validation guarantees a difficulty in {Easy, Medium, Hard} here, so it
        # is a concrete Difficulty (never None) for the stored record (Req 1.4).
        assert submission.difficulty is not None  # noqa: S101 (invariant from validation)

        # Req 1.7 / 1.8 -- initialize SRS state then apply the submitted rating as
        # the first recorded rating (creation and review share one code path).
        new_state = schedule(initial_state(), submission.rating, today)

        # Req 1.9 -- Status is always derived from the most recent rating.
        status = derive_status(submission.rating)

        # Req 1.6 -- omitted optional text fields are "" and time taken stays
        # unset; the Submission already carries those defaults, so pass them
        # through. The title is stored exactly as submitted (validation trims
        # only to *measure* length; it does not mandate storing a trimmed value).
        record = ProblemRecord(
            id=None,
            title=submission.title,
            url=submission.url,
            difficulty=submission.difficulty,
            pattern=submission.pattern,
            company=submission.company,
            notes=submission.notes,
            time_taken_minutes=submission.time_taken_minutes,
            status=status,
            most_recent_rating=submission.rating,
            ease_factor=new_state.ease_factor,
            interval_days=new_state.interval_days,
            repetition_count=new_state.repetition_count,
            next_review_date=new_state.next_review_date,
            created_date=today,
            last_reviewed_at=None,
        )

        # Req 1.1 -- persist; the store returns a copy carrying the assigned id.
        persisted = self._store.insert(record)
        return Result.ok(persisted)

    def edit(
        self, problem_id: int, edit: EditFields
    ) -> Result[ProblemRecord, EditError]:
        """Edit non-scheduling attributes of an existing record (Req 2).

        Looks up the record, validates the edit, and -- only when both succeed --
        applies the supplied non-scheduling attributes while preserving the
        record's identity and full scheduling state, then persists it.

        The error channel carries either a :class:`NotFoundError` (the id is
        unknown) or a ``list`` of
        :class:`~prep_tracker.domain.validation.ValidationError` (the edit is
        invalid). On *either* rejection nothing is written, so the stored record
        is left exactly as it was (Req 2.2, 2.4, 2.5).

        Flow:

        1. **Not found (Req 2.5).** If no record has ``problem_id`` the edit is
           rejected with :class:`NotFoundError` and **nothing is written** --
           there is no record to update.
        2. **Invalid (Req 2.2, 2.4).** Otherwise the edit is validated; on any
           violation its errors are returned and the stored record is left
           **unchanged** (``update`` is never called).
        3. **Valid (Req 2.1, 2.3).** Each *provided* (non-``None``) field of the
           :class:`~prep_tracker.domain.models.EditFields` overrides the matching
           attribute of the existing record; every omitted (``None``) field keeps
           its existing value. Because :class:`EditFields` carries only the
           non-scheduling attributes, the Status, Ease_Factor, Interval,
           Repetition_Count and Next_Review_Date -- along with the id,
           most-recent rating, created date and last-reviewed timestamp -- are
           preserved unchanged (Req 2.3). The updated record is then persisted
           (Req 2.1) and returned.

        A ``None`` edit field always means "leave this attribute unchanged",
        including for ``time_taken_minutes``: :class:`EditFields` provides no
        separate sentinel for "clear the time taken", so an unset time taken can
        only be left as-is here, never cleared (matching the design, which would
        use an explicit sentinel if clearing were intended).

        Args:
            problem_id: The id of the record to edit.
            edit: The fields to change; every ``None`` field is left unchanged.

        Returns:
            ``Result.ok(record)`` with the persisted, updated record on success;
            ``Result.err(NotFoundError(...))`` when no record has ``problem_id``
            (Req 2.5); or ``Result.err(errors)`` carrying every
            :class:`~prep_tracker.domain.validation.ValidationError` found when
            the edit is invalid (Req 2.2, 2.4).

        Raises:
            prep_tracker.persistence.store.StoreWriteError: If the underlying
                write fails. As with ``create``, this infrastructure error is
                propagated rather than returned on the error channel, and the
                last committed store state is left intact (Req 7.5).
        """
        # Req 2.5 -- a missing record is rejected with a not-found error and
        # nothing is written; there is no stored record to modify.
        existing = self._store.get(problem_id)
        if existing is None:
            return Result.err(
                NotFoundError(
                    problem_id,
                    f"No Problem_Record with id {problem_id} was found; "
                    "the edit was not applied.",
                )
            )

        # Req 2.2 / 2.4 -- validate before mutating; on any violation return the
        # errors and leave the stored record unchanged (update is not called).
        errors = validate_edit(edit)
        if errors:
            return Result.err(errors)

        # Req 2.1 / 2.3 -- apply only the provided (non-None) non-scheduling
        # attributes and preserve everything else. EditFields exposes only the
        # non-scheduling fields, so dataclasses.replace keeps Status, Ease_Factor,
        # Interval, Repetition_Count and Next_Review_Date (and id, most-recent
        # rating, created/last-reviewed timestamps) intact (Req 2.3). A None field
        # means "leave unchanged" for every attribute, time taken included.
        changes = {
            field: value
            for field, value in (
                ("title", edit.title),
                ("url", edit.url),
                ("difficulty", edit.difficulty),
                ("pattern", edit.pattern),
                ("company", edit.company),
                ("notes", edit.notes),
                ("time_taken_minutes", edit.time_taken_minutes),
            )
            if value is not None
        }
        updated = replace(existing, **changes)

        # Req 2.1 -- persist the updated record (scheduling state preserved).
        self._store.update(updated)
        return Result.ok(updated)
